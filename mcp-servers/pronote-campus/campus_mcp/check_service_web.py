"""Read-only check of the HYPERPLANNING "Service Web" (official API), for the IT team.

Run it from inside the university network once the Service Web is switched on:

    campus-mcp-check-service-web https://edt-univ-evry.pronote-campus.net/hpsw/wsdl/RpcEncoded

It downloads the WSDL (the API's description) with the Service Web account and lists the
operations this server will need for automatic timetables (no iCal link to paste). It reads
no student or teacher data.
"""

from __future__ import annotations

import argparse
import getpass
import re
import sys

import httpx

NEEDED = {
    "Find a student from their CAS login": ["TousLesEtudiants", "IdentifiantsCASTableauDEtudiants",
                                            "AccederEtudiantParIdentifiant"],
    "Find a teacher from their CAS login": ["TousLesEnseignants", "IdentifiantsCASTableauDEnseignants",
                                            "AccederEnseignantParIdentifiant"],
    "Timetable as iCal": ["IcalEtudiant", "IcalEnseignant"],
    "Courses between two dates": ["CoursEtudiantEntre2Dates", "CoursEnseignantEntre2Dates",
                                  "DetailDesSeancesPlaceesTableauDeCours", "MatieresTableauDeCours",
                                  "TypesTableauDeCours", "SallesDuCours", "EnseignantsDuCours"],
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wsdl_url")
    ap.add_argument("--user", help="Service Web account (HTTP Basic)")
    args = ap.parse_args()
    auth = None
    if args.user:
        auth = (args.user, getpass.getpass("Service Web password: "))
    try:
        resp = httpx.get(args.wsdl_url, auth=auth, timeout=30, follow_redirects=True)
    except httpx.HTTPError as exc:
        sys.exit(f"Could not reach {args.wsdl_url}: {exc}")
    print(f"HTTP {resp.status_code}, {len(resp.content)} bytes")
    if resp.status_code != 200 or b"definitions" not in resp.content[:2000]:
        sys.exit("This is not a WSDL document. Check the URL and that the Service Web is enabled.")
    text = resp.text
    ops = set(re.findall(r'<(?:wsdl:)?operation\s+name="([^"]+)"', text))
    style = "rpc/encoded" if 'use="encoded"' in text else "document/literal" if 'use="literal"' in text else "?"
    print(f"{len(ops)} operations, SOAP style: {style}\n")
    ok = True
    for need, names in NEEDED.items():
        missing = [n for n in names if n not in ops]
        ok &= not missing
        print(f"[{'ok' if not missing else 'MISSING'}] {need}" + (f"  (missing: {', '.join(missing)})" if missing else ""))
    print("\nSend this output (it contains no personal data) to whoever deploys the MCP server.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
