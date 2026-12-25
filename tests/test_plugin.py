import json
from pathlib import Path

from anx_model_proxy import auto_login, codex_auth, local_proxy, server


def test_manifest_is_valid_v2():
    manifest = json.loads((Path(__file__).resolve().parents[1] / "mcp-service.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == 2
    assert manifest["name"] == "model-proxy"
    assert manifest["health"]["path"] == "/healthz"


def test_totp_and_mail_code_and_local_ip_pool(tmp_path):
    code, rem = codex_auth.generate_totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", for_time=59, digits=6)
    assert code == "287082"
    assert 0 < rem <= 30

    mc, _, _ = auto_login.extract_mail_code('{"code":"691075","success":true}', content_type="application/json")
    assert mc == "691075"
    assert auto_login.extract_mail_code("<style>body{color:#000000}</style><body>Hi</body>", content_type="text/html")[0] is None

    store = local_proxy.Store(tmp_path / "state")
    tok = store.rotate_token("custom-token-12345")
    assert store.authorized("Bearer " + tok)

    cfg = local_proxy.OxylabsConfig(mode="local_ip_pool", local_ips="199.7.140.115,199.7.140.122")
    store.set_oxylabs(cfg)
    a1 = local_proxy.Account("a1", auth_mode="oauth")
    a2 = local_proxy.Account("a2", auth_mode="oauth")
    assert a1.local_address(store.get_oxylabs(), 0) == "199.7.140.115"
    assert a2.local_address(store.get_oxylabs(), 1) == "199.7.140.122"

    recs = server.parse_import_records("u@example.com----pw----JBSWY3DPEHPK3PXP----http://host/getcode?id=u@example.com")
    assert recs[0]["mail_code_url"] == "http://host/getcode?id=u@example.com"
