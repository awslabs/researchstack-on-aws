"""Tests for core/config.py — config loading and validation."""

import pytest
from pathlib import Path
from unittest.mock import patch

from core.config import ServerConfig, ServiceCatalogConfig, get_config
import core.config as config_module


@pytest.fixture(autouse=True)
def reset_singleton():
    """Reset the config singleton before each test so tests are independent."""
    config_module._config = None
    yield
    config_module._config = None


class TestServerConfigDefaults:
    def test_defaults(self):
        config = ServerConfig()
        assert config.deployment_mode == "direct"
        assert config.deletion_protection is False
        assert config.service_catalog.region == "us-east-1"
        assert config.service_catalog.portfolio_id is None

    def test_frozen(self):
        config = ServerConfig()
        with pytest.raises(AttributeError):
            config.deployment_mode = "service-catalog"


class TestServerConfigValidation:
    def test_invalid_deployment_mode_raises(self):
        with pytest.raises(ValueError, match="Invalid deployment_mode"):
            ServerConfig(deployment_mode="invalid")

    def test_sc_mode_without_region_raises(self):
        sc = ServiceCatalogConfig(region="")
        with pytest.raises(ValueError, match="region is required"):
            ServerConfig(deployment_mode="service-catalog", service_catalog=sc)

    def test_sc_mode_with_region_passes(self):
        sc = ServiceCatalogConfig(region="eu-west-1")
        config = ServerConfig(deployment_mode="service-catalog", service_catalog=sc)
        assert config.deployment_mode == "service-catalog"
        assert config.service_catalog.region == "eu-west-1"


class TestGetConfig:
    def test_loads_from_yaml(self, tmp_path):
        yaml_content = """
deployment_mode: service-catalog
deletion_protection: true
service_catalog:
  region: eu-west-1
  portfolio_id: port-abc123
"""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(yaml_content)

        # Patch the path resolution so get_config() reads our temp file
        with patch("core.config.Path") as mock_path:
            mock_path.return_value.parent.parent.__truediv__ = lambda self, name: config_file
            # Also make .exists() return True on the resolved path
            config_file_mock = mock_path.return_value.parent.parent.__truediv__.return_value = config_file

            result = get_config()

        assert result.deployment_mode == "service-catalog"
        assert result.deletion_protection is True
        assert result.service_catalog.region == "eu-west-1"
        assert result.service_catalog.portfolio_id == "port-abc123"

    def test_missing_yaml_uses_defaults(self, tmp_path):
        """When config.yaml doesn't exist, all defaults apply."""
        fake_path = tmp_path / "nonexistent.yaml"

        with patch("core.config.Path") as mock_path:
            mock_path.return_value.parent.parent.__truediv__ = lambda self, name: fake_path

            result = get_config()

        assert result.deployment_mode == "direct"
        assert result.deletion_protection is False

    def test_singleton_returns_same_object(self):
        """get_config() returns the same object on repeated calls."""
        config1 = get_config()
        config2 = get_config()
        assert config1 is config2


class TestEnvVarOverrides:
    """Env vars override config.yaml / defaults (precedence: env > yaml > default)."""

    def _point_at(self, monkeypatch, config_file: Path):
        """Make get_config() read the given config.yaml path (or a missing one)."""
        real_truediv = Path.__truediv__

        def fake_truediv(self, other):
            if other == "config.yaml":
                return config_file
            return real_truediv(self, other)

        monkeypatch.setattr(Path, "__truediv__", fake_truediv)

    def test_env_overrides_deployment_mode_over_yaml(self, monkeypatch, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text("deployment_mode: direct\n")
        self._point_at(monkeypatch, config_file)
        monkeypatch.setenv("RESEARCHSTACK_DEPLOYMENT_MODE", "service-catalog")

        result = get_config()

        assert result.deployment_mode == "service-catalog"

    def test_env_applies_when_yaml_missing(self, monkeypatch, tmp_path):
        """Env vars take effect even with no config.yaml (packaged-install case)."""
        self._point_at(monkeypatch, tmp_path / "nonexistent.yaml")
        monkeypatch.setenv("RESEARCHSTACK_DEPLOYMENT_MODE", "service-catalog")
        monkeypatch.setenv("RESEARCHSTACK_SC_REGION", "us-west-2")
        monkeypatch.setenv("RESEARCHSTACK_SC_PORTFOLIO_ID", "port-env123")

        result = get_config()

        assert result.deployment_mode == "service-catalog"
        assert result.service_catalog.region == "us-west-2"
        assert result.service_catalog.portfolio_id == "port-env123"

    def test_env_sc_region_and_portfolio_override_yaml(self, monkeypatch, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "deployment_mode: service-catalog\n"
            "service_catalog:\n"
            "  region: eu-west-1\n"
            "  portfolio_id: port-fromyaml\n"
        )
        self._point_at(monkeypatch, config_file)
        monkeypatch.setenv("RESEARCHSTACK_SC_REGION", "ap-southeast-2")
        monkeypatch.setenv("RESEARCHSTACK_SC_PORTFOLIO_ID", "port-fromenv")

        result = get_config()

        assert result.service_catalog.region == "ap-southeast-2"
        assert result.service_catalog.portfolio_id == "port-fromenv"

    def test_deletion_protection_env_true_overrides_yaml_false(self, monkeypatch, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text("deletion_protection: false\n")
        self._point_at(monkeypatch, config_file)
        monkeypatch.setenv("RESEARCHSTACK_DELETION_PROTECTION", "true")

        result = get_config()

        assert result.deletion_protection is True

    def test_deletion_protection_env_false_overrides_yaml_true(self, monkeypatch, tmp_path):
        """'set to false' must be distinguishable from 'not set' — the bool trap."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text("deletion_protection: true\n")
        self._point_at(monkeypatch, config_file)
        monkeypatch.setenv("RESEARCHSTACK_DELETION_PROTECTION", "false")

        result = get_config()

        assert result.deletion_protection is False

    def test_yaml_used_when_env_absent(self, monkeypatch, tmp_path):
        """No env vars set — values come from config.yaml."""
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            "deployment_mode: service-catalog\n"
            "service_catalog:\n"
            "  region: eu-central-1\n"
        )
        self._point_at(monkeypatch, config_file)
        for var in (
            "RESEARCHSTACK_DEPLOYMENT_MODE",
            "RESEARCHSTACK_DELETION_PROTECTION",
            "RESEARCHSTACK_SC_REGION",
            "RESEARCHSTACK_SC_PORTFOLIO_ID",
        ):
            monkeypatch.delenv(var, raising=False)

        result = get_config()

        assert result.deployment_mode == "service-catalog"
        assert result.service_catalog.region == "eu-central-1"

    def test_invalid_env_deployment_mode_raises(self, monkeypatch, tmp_path):
        """A bad env value hits the same validation as a bad yaml value."""
        self._point_at(monkeypatch, tmp_path / "nonexistent.yaml")
        monkeypatch.setenv("RESEARCHSTACK_DEPLOYMENT_MODE", "bogus")

        with pytest.raises(ValueError, match="Invalid deployment_mode"):
            get_config()

    def test_access_mode_defaults_to_end_user(self, monkeypatch, tmp_path):
        self._point_at(monkeypatch, tmp_path / "nonexistent.yaml")
        monkeypatch.delenv("RESEARCHSTACK_SC_ACCESS_MODE", raising=False)

        result = get_config()

        assert result.service_catalog.access_mode == "end-user"

    def test_env_overrides_access_mode(self, monkeypatch, tmp_path):
        self._point_at(monkeypatch, tmp_path / "nonexistent.yaml")
        monkeypatch.setenv("RESEARCHSTACK_SC_ACCESS_MODE", "admin")

        result = get_config()

        assert result.service_catalog.access_mode == "admin"

    def test_invalid_access_mode_raises(self, monkeypatch, tmp_path):
        self._point_at(monkeypatch, tmp_path / "nonexistent.yaml")
        monkeypatch.setenv("RESEARCHSTACK_SC_ACCESS_MODE", "superuser")

        with pytest.raises(ValueError, match="Invalid service_catalog.access_mode"):
            get_config()
