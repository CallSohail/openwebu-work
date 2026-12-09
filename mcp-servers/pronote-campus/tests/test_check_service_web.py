import sys

import httpx
import pytest

from campus_mcp import check_service_web

WSDL = """<?xml version="1.0"?><definitions xmlns="http://schemas.xmlsoap.org/wsdl/"><portType name="IHpSvcWEtudiants">
<operation name="TousLesEtudiants"/><operation name="IdentifiantsCASTableauDEtudiants"/>
<operation name="AccederEtudiantParIdentifiant"/><operation name="IcalEtudiant"/></portType>
<binding><operation name="x"><input><body use="encoded"/></input></operation></binding></definitions>"""


def test_reports_missing_operations(monkeypatch, capsys):
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, text=WSDL))
    monkeypatch.setattr(sys, "argv", ["x", "https://hp.example/hpsw/wsdl/RpcEncoded"])
    with pytest.raises(SystemExit) as end:
        check_service_web.main()
    out = capsys.readouterr().out
    assert end.value.code == 1
    assert "[ok] Find a student from their CAS login" in out
    assert "[MISSING] Find a teacher" in out and "rpc/encoded" in out
