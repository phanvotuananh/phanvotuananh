"""Reading the OpenMetadata connection out of an mcp.json."""

import json

import pytest

from omdq.mcp_config import (
    McpConfigError,
    connection_from_file,
    expand,
    load_mcp_config,
    pick_server,
)


@pytest.fixture
def write_mcp(tmp_path):
    def _write(payload, name="mcp.json"):
        path = tmp_path / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return str(path)

    return _write


class TestReading:
    def test_stdio_server_with_env(self, write_mcp):
        path = write_mcp({
            "mcpServers": {
                "openmetadata": {
                    "command": "uvx",
                    "args": ["mcp-openmetadata"],
                    "env": {
                        "OPENMETADATA_HOST_PORT": "http://localhost:8585",
                        "OPENMETADATA_JWT_TOKEN": "secret-token",
                    },
                }
            }
        })
        conn = connection_from_file(path)
        assert conn.host_port == "http://localhost:8585"
        assert conn.token == "secret-token"
        assert conn.transport == "stdio"

    def test_http_server_with_bearer_header(self, write_mcp):
        path = write_mcp({
            "mcpServers": {
                "om": {
                    "type": "http",
                    "url": "https://om.example.com/mcp",
                    "headers": {"Authorization": "Bearer abc123"},
                }
            }
        })
        conn = connection_from_file(path)
        assert conn.host_port == "https://om.example.com"
        assert conn.token == "abc123"

    def test_vscode_servers_key(self, write_mcp):
        path = write_mcp({
            "servers": {"openmetadata": {"env": {"OPENMETADATA_HOST_PORT": "http://om:8585"}}}
        })
        assert connection_from_file(path).host_port == "http://om:8585"

    def test_a_bare_server_entry(self, write_mcp):
        path = write_mcp({"command": "uvx", "env": {"OPENMETADATA_HOST_PORT": "http://om:8585"}})
        assert connection_from_file(path).host_port == "http://om:8585"


class TestServerSelection:
    def test_openmetadata_is_picked_out_of_a_crowd(self, write_mcp):
        path = write_mcp({
            "mcpServers": {
                "github": {"url": "https://api.github.com/mcp"},
                "filesystem": {"command": "npx", "args": ["-y", "@mcp/fs"]},
                "catalog": {"env": {"OPENMETADATA_HOST_PORT": "http://om:8585"}},
            }
        })
        assert connection_from_file(path).server_name == "catalog"

    def test_an_explicit_name_wins(self, write_mcp):
        path = write_mcp({
            "mcpServers": {
                "a": {"env": {"OPENMETADATA_HOST_PORT": "http://a:8585"}},
                "b": {"env": {"OPENMETADATA_HOST_PORT": "http://b:8585"}},
            }
        })
        assert connection_from_file(path, "b").host_port == "http://b:8585"

    def test_an_unknown_name_lists_what_is_available(self, write_mcp):
        path = write_mcp({"mcpServers": {"a": {"url": "http://a/mcp"}}})
        with pytest.raises(McpConfigError, match="available"):
            connection_from_file(path, "nope")

    def test_ambiguity_asks_rather_than_guesses(self):
        servers = {"one": {"url": "http://one/mcp"}, "two": {"url": "http://two/mcp"}}
        with pytest.raises(McpConfigError, match="--mcp-server"):
            pick_server(servers)

    def test_a_lone_server_needs_no_hint(self):
        name, _ = pick_server({"only": {"url": "http://only/mcp"}})
        assert name == "only"


class TestEnvironmentExpansion:
    def test_plain_variable(self, monkeypatch):
        monkeypatch.setenv("OM_URL", "http://real:8585")
        assert expand("${OM_URL}") == "http://real:8585"
        assert expand("$OM_URL") == "http://real:8585"

    def test_default_is_used_when_unset(self, monkeypatch):
        monkeypatch.delenv("NOPE", raising=False)
        assert expand("${NOPE:-http://fallback:8585}") == "http://fallback:8585"

    def test_process_env_supplies_a_missing_token(self, write_mcp, monkeypatch):
        monkeypatch.setenv("OPENMETADATA_JWT_TOKEN", "from-env")
        path = write_mcp({
            "mcpServers": {"om": {"env": {"OPENMETADATA_HOST_PORT": "http://om:8585"}}}
        })
        assert connection_from_file(path).token == "from-env"


class TestErrors:
    def test_missing_file(self):
        with pytest.raises(McpConfigError, match="not found"):
            connection_from_file("/nonexistent/mcp.json")

    def test_invalid_json(self, tmp_path):
        path = tmp_path / "bad.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(McpConfigError, match="not valid JSON"):
            connection_from_file(str(path))

    def test_no_server_map(self, write_mcp):
        with pytest.raises(McpConfigError, match="no server map"):
            load_mcp_config(write_mcp({"unrelated": True}))

    def test_a_server_that_says_nothing_useful(self, write_mcp, monkeypatch):
        monkeypatch.delenv("OPENMETADATA_HOST_PORT", raising=False)
        path = write_mcp({"mcpServers": {"om": {"command": "uvx", "args": ["something"]}}})
        with pytest.raises(McpConfigError, match="does not say where"):
            connection_from_file(path)


class TestRedaction:
    def test_the_token_is_never_printed_whole(self, write_mcp):
        secret = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.signature"
        path = write_mcp({
            "mcpServers": {
                "om": {"env": {"OPENMETADATA_HOST_PORT": "http://om:8585",
                               "OPENMETADATA_JWT_TOKEN": secret}}
            }
        })
        shown = connection_from_file(path).redacted()["token"]
        assert secret not in shown
        assert "eyJhbG" in shown
