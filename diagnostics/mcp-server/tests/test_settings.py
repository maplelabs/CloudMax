"""Unit tests for configuration parsing in src/config/settings.py.

Pure logic: no network, database, or Kafka broker involved.
"""
from src.config.settings import Settings


def test_defaults_are_local_and_safe():
    s = Settings(_env_file=None)
    assert s.kafka_bootstrap_servers == "localhost:9092"
    assert s.postgres_host == "localhost"
    assert s.use_ssl is False
    assert s.lag_threshold_warning < s.lag_threshold_critical


def test_env_vars_override_defaults(monkeypatch):
    monkeypatch.setenv("KAFKA_BOOTSTRAP_SERVERS", "broker-1:9092,broker-2:9092")
    monkeypatch.setenv("POSTGRES_PORT", "6543")
    monkeypatch.setenv("LAG_THRESHOLD_CRITICAL", "9999")

    s = Settings(_env_file=None)

    assert s.kafka_bootstrap_servers == "broker-1:9092,broker-2:9092"
    assert s.postgres_port == 6543
    assert s.lag_threshold_critical == 9999


def test_get_kafka_config_includes_required_timeouts():
    s = Settings(_env_file=None, kafka_bootstrap_servers="kafka:9092")

    config = s.get_kafka_config()

    assert config["bootstrap.servers"] == "kafka:9092"
    assert config["security.protocol"] == "PLAINTEXT"
    assert config["socket.timeout.ms"] == 10000
    assert "sasl.mechanism" not in config
    assert "sasl.username" not in config
    assert "sasl.password" not in config


def test_get_kafka_config_includes_sasl_when_configured():
    s = Settings(
        _env_file=None,
        kafka_sasl_mechanism="PLAIN",
        kafka_sasl_username="user",
        kafka_sasl_password="pass",
    )

    config = s.get_kafka_config()

    assert config["sasl.mechanism"] == "PLAIN"
    assert config["sasl.username"] == "user"
    assert config["sasl.password"] == "pass"


def test_get_postgres_connection_params():
    s = Settings(
        _env_file=None,
        postgres_host="db-host",
        postgres_port=5433,
        postgres_database="mydb",
        postgres_user="myuser",
        postgres_password="mypass",
        postgres_timeout=5,
    )

    params = s.get_postgres_connection_params()

    assert params == {
        "host": "db-host",
        "port": 5433,
        "database": "mydb",
        "user": "myuser",
        "password": "mypass",
        "connect_timeout": 5,
    }


def test_get_ssl_context_returns_none_when_ssl_disabled():
    s = Settings(_env_file=None, use_ssl=False)
    assert s.get_ssl_context() is None
    assert s.get_client_ssl_context() is None
