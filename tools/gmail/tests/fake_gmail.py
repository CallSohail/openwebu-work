"""A small fake Gmail: IMAP (with X-GM-* extensions) and SMTP over real TLS.

It is not a full IMAP server. It implements what the Gmail tool uses, with
Gmail's semantics: one message store, labels shown as folders, All Mail,
Trash and Spam outside All Mail, X-GM-RAW search, X-GM-MSGID / X-GM-THRID.
"""

import base64
import email
import re
import socketserver
import ssl
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from email.policy import compat32
from pathlib import Path

import importlib.util

_spec = importlib.util.spec_from_file_location("gmail_tool_for_fake", Path(__file__).resolve().parent.parent / "gmail.py")
_g = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_g)
tokenize, utf7_encode, utf7_decode = _g._tokenize, _g._utf7_encode, _g._utf7_decode

APP_PASSWORD = "abcdefghijklmnop"
OAUTH_TOKEN = "ya29.good-token"
ADDRESS = "me@gmail.com"

SPECIAL = {
    "[Gmail]/All Mail": "\\All", "[Gmail]/Sent Mail": "\\Sent", "[Gmail]/Drafts": "\\Drafts",
    "[Gmail]/Trash": "\\Trash", "[Gmail]/Spam": "\\Junk", "[Gmail]/Starred": "\\Flagged", "[Gmail]/Important": "\\Important",
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def make_cert(directory: Path) -> Path:
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
         "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1", "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True)
    return cert


class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self.msgs = {}  # msgid -> dict
        self.next_msgid = 0x18C0000000000000
        self.user_labels = ["Work", "Receipts", "Reçus/2026"]
        self.uids = {}  # folder -> {msgid: uid}
        self.next_uid = {}
        self.uidvalidity = 7
        self.sent = []  # (from, rcpts, bytes) from SMTP
        self.logins = 0
        self.fail_next_fetch = 0
        self.commands = []

    def add(self, raw, labels=("\\Inbox",), flags=(), when=None, loc="all", thrid=None, category="primary"):
        with self.lock:
            self.next_msgid += 17
            mid = self.next_msgid
            if isinstance(raw, str):
                raw = raw.encode()
            raw = raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            self.msgs[mid] = {"raw": raw, "labels": set(labels), "flags": set(flags), "loc": loc,
                              "date": when or datetime.now(timezone.utc), "thrid": thrid or mid, "cat": category}
            return mid

    # ---- folder membership
    def folders(self):
        return ["INBOX", "[Gmail]"] + list(SPECIAL) + self.user_labels

    def members(self, folder):
        out = []
        for mid, m in sorted(self.msgs.items()):
            loc, labels = m["loc"], m["labels"]
            ok = {
                "INBOX": loc == "all" and "\\Inbox" in labels,
                "[Gmail]/All Mail": loc == "all",
                "[Gmail]/Sent Mail": loc == "all" and "\\Sent" in labels,
                "[Gmail]/Drafts": loc == "all" and "\\Draft" in labels,
                "[Gmail]/Trash": loc == "trash",
                "[Gmail]/Spam": loc == "spam",
                "[Gmail]/Starred": loc == "all" and "\\Flagged" in m["flags"],
                "[Gmail]/Important": loc == "all" and "\\Important" in labels,
            }.get(folder, loc == "all" and folder in labels)
            if ok:
                out.append(mid)
        return out

    def uidmap(self, folder):
        umap = self.uids.setdefault(folder, {})
        for mid in self.members(folder):
            if mid not in umap:
                self.next_uid[folder] = self.next_uid.get(folder, 0) + 1
                umap[mid] = self.next_uid[folder]
        members = set(self.members(folder))
        return {mid: uid for mid, uid in umap.items() if mid in members}

    def place(self, mid, folder):
        """Apply Gmail's 'move to folder' semantics."""
        m = self.msgs[mid]
        if folder == "[Gmail]/Trash":
            m["loc"] = "trash"
        elif folder == "[Gmail]/Spam":
            m["loc"] = "spam"
        elif folder == "INBOX":
            m["loc"] = "all"
            m["labels"].add("\\Inbox")
        elif folder in self.user_labels:
            m["loc"] = "all"
            m["labels"].add(folder)

    def remove_from(self, mid, folder):
        m = self.msgs[mid]
        if folder in ("[Gmail]/Trash", "[Gmail]/Spam", "[Gmail]/All Mail", "[Gmail]/Drafts"):
            del self.msgs[mid]
        elif folder == "INBOX":
            m["labels"].discard("\\Inbox")
        elif folder in self.user_labels:
            m["labels"].discard(folder)

    # ---- search
    def gm_raw(self, mid, query):
        m = self.msgs[mid]
        msg = email.message_from_bytes(m["raw"], policy=compat32)
        hdr = lambda n: str(_g._dh(msg.get(n) or "")).lower()
        body = _g._analyse(msg)["body"].lower()
        now = datetime.now(timezone.utc)
        for neg, tok in re.findall(r'(-?)((?:\w+:)?"[^"]*"|\S+)', query):
            tok = tok.strip()
            key, _, val = tok.partition(":") if re.match(r"^[a-z_]+:", tok) else ("", "", tok)
            val = val.strip('"').lower()
            if key == "in":
                r = {"inbox": "\\Inbox" in m["labels"], "sent": "\\Sent" in m["labels"], "drafts": "\\Draft" in m["labels"],
                     "chats": False, "snoozed": False, "scheduled": False}.get(val, False)
            elif key == "is":
                r = {"unread": "\\Seen" not in m["flags"], "read": "\\Seen" in m["flags"], "starred": "\\Flagged" in m["flags"],
                     "important": "\\Important" in m["labels"]}.get(val, False)
            elif key == "label":
                r = any(l.lower() == val for l in m["labels"])
            elif key == "category":
                r = m["cat"] == val
            elif key == "from":
                r = val in hdr("From")
            elif key == "to":
                r = val in hdr("To") or val in hdr("Cc")
            elif key == "subject":
                r = val in hdr("Subject")
            elif key == "has":
                r = val == "attachment" and bool(_g._analyse(msg)["attachments"])
            elif key in ("newer_than", "older_than"):
                n = int(val[:-1]) * {"d": 1, "m": 30, "y": 365}[val[-1]]
                r = m["date"] >= now - timedelta(days=n) if key == "newer_than" else m["date"] < now - timedelta(days=n)
            else:
                r = val in hdr("Subject") or val in body or val in hdr("From")
            if bool(neg) == r:
                return False
        return True

    def search(self, folder, toks):
        umap = self.uidmap(folder)
        mids = list(umap)

        def match(mid, t):
            i = 0
            ok = True
            while i < len(t):
                k = str(t[i]).upper()
                if k == "OR":
                    a, na = parse_one(t, i + 1)
                    b, nb = parse_one(t, na)
                    ok = ok and (match(mid, a) or match(mid, b))
                    i = nb
                    continue
                if k == "ALL":
                    i += 1
                elif k == "UNSEEN":
                    ok = ok and "\\Seen" not in self.msgs[mid]["flags"]
                    i += 1
                elif k == "X-GM-MSGID":
                    ok = ok and mid == int(t[i + 1])
                    i += 2
                elif k == "X-GM-THRID":
                    ok = ok and self.msgs[mid]["thrid"] == int(t[i + 1])
                    i += 2
                elif k == "X-GM-RAW":
                    q = t[i + 1]
                    q = q.decode() if isinstance(q, bytes) else q
                    ok = ok and self.gm_raw(mid, q)
                    i += 2
                elif k == "HEADER":
                    msg = email.message_from_bytes(self.msgs[mid]["raw"], policy=compat32)
                    ok = ok and str(t[i + 2]).lower() in str(msg.get(str(t[i + 1])) or "").lower()
                    i += 3
                elif k == "CHARSET":
                    i += 2
                else:
                    raise ValueError(f"unsupported search key {k}")
            return ok

        def parse_one(t, i):
            k = str(t[i]).upper()
            if k == "OR":
                a, na = parse_one(t, i + 1)
                b, nb = parse_one(t, na)
                return t[i:nb], nb
            width = {"X-GM-MSGID": 2, "X-GM-THRID": 2, "X-GM-RAW": 2, "HEADER": 3}.get(k, 1)
            return t[i:i + width], i + width

        return sorted(umap[mid] for mid in mids if match(mid, toks))


def imap_date(dt):
    return f'"{dt.day:02d}-{MONTHS[dt.month - 1]}-{dt.year} {dt:%H:%M:%S} +0000"'


def lit(data: bytes) -> bytes:
    return b"{%d}\r\n" % len(data) + data


class IMAPHandler(socketserver.StreamRequestHandler):
    store: Store = None

    def send(self, line):
        if isinstance(line, str):
            line = line.encode()
        self.wfile.write(line + b"\r\n")
        self.wfile.flush()

    def read_command(self):
        """Read one command, resolving {n} literals. Returns (bytes-with-placeholders, literals)."""
        buf, lits = b"", []
        while True:
            line = self.rfile.readline()
            if not line:
                return None, None
            m = re.search(rb"\{(\d+)\+?\}\r\n$", line)
            if not m:
                return buf + line.rstrip(b"\r\n"), lits
            buf += line[:m.start()] + b"\x00" + str(len(lits)).encode() + b"\x00"
            self.send("+ go ahead")
            lits.append(self.rfile.read(int(m.group(1))))

    def handle(self):
        st = self.store
        self.selected = None
        self.authed = False
        self.send("* OK Gimap ready")
        while True:
            line, lits = self.read_command()
            if line is None:
                return
            toks = tokenize(line, lits)
            if len(toks) < 2:
                continue
            tag, cmd, args = str(toks[0]), str(toks[1]).upper(), toks[2:]
            st.commands.append((cmd, [a if not isinstance(a, bytes) else a[:60] for a in args[:4]]))
            try:
                with st.lock:
                    if self.dispatch(tag, cmd, args) == "BYE":
                        return
            except Exception as exc:  # report as BAD, like a server would
                self.send(f"{tag} BAD {type(exc).__name__}: {exc}")

    def dispatch(self, tag, cmd, args):
        st = self.store
        if cmd == "CAPABILITY":
            self.send("* CAPABILITY IMAP4rev1 UNSELECT IDLE NAMESPACE QUOTA ID XLIST CHILDREN X-GM-EXT-1 UIDPLUS COMPRESS=DEFLATE ENABLE MOVE CONDSTORE ESEARCH UTF8=ACCEPT LIST-EXTENDED LIST-STATUS LITERAL- SPECIAL-USE APPENDLIMIT=35651584 AUTH=XOAUTH2 AUTH=PLAIN")
            return self.send(f"{tag} OK Thats all she wrote!")
        if cmd == "LOGOUT":
            self.send("* BYE LOGOUT Requested")
            self.send(f"{tag} OK 73 GoodBye")
            return "BYE"
        if cmd == "NOOP":
            return self.send(f"{tag} OK Success")
        if cmd == "LOGIN":
            user, pw = str(args[0]), str(args[1])
            st.logins += 1
            if pw == "normalpasswordab" and user == ADDRESS:
                return self.send(f"{tag} NO [ALERT] Application-specific password required: https://support.google.com/accounts/answer/185833 (Failure)")
            if user == ADDRESS and pw == APP_PASSWORD:
                self.authed = True
                return self.send(f"{tag} OK {ADDRESS} authenticated (Success)")
            return self.send(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)")
        if cmd == "AUTHENTICATE":
            self.send("+ ")
            resp = base64.b64decode(self.rfile.readline().strip()).decode()
            st.logins += 1
            if resp == f"user={ADDRESS}\x01auth=Bearer {OAUTH_TOKEN}\x01\x01":
                self.authed = True
                return self.send(f"{tag} OK {ADDRESS} authenticated (Success)")
            return self.send(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials (Failure)")
        if not self.authed:
            return self.send(f"{tag} BAD not authenticated")
        if cmd == "LIST":
            for f in st.folders():
                flags = ["\\HasNoChildren"]
                if f == "[Gmail]":
                    flags = ["\\HasChildren", "\\Noselect"]
                if f in SPECIAL:
                    flags.append(SPECIAL[f])
                name = utf7_encode(f)
                self.send(f'* LIST ({" ".join(flags)}) "/" "{name}"')
            return self.send(f"{tag} OK Success")
        if cmd in ("SELECT", "EXAMINE"):
            name = utf7_decode(str(args[0]))
            if name not in st.folders() or name == "[Gmail]":
                return self.send(f"{tag} NO [NONEXISTENT] Unknown Mailbox: {name} (Failure)")
            self.selected = name
            umap = st.uidmap(name)
            self.send(f"* {len(umap)} EXISTS")
            self.send(f"* OK [UIDVALIDITY {st.uidvalidity}] UIDs valid.")
            return self.send(f"{tag} OK [READ-WRITE] {name} selected. (Success)")
        if cmd == "CLOSE" or cmd == "UNSELECT":
            self.selected = None
            return self.send(f"{tag} OK Returned to authenticated state. (Success)")
        if cmd == "STATUS":
            name = utf7_decode(str(args[0]))
            mids = st.members(name)
            unseen = sum(1 for m in mids if "\\Seen" not in st.msgs[m]["flags"])
            self.send(f'* STATUS "{utf7_encode(name)}" (MESSAGES {len(mids)} UNSEEN {unseen})')
            return self.send(f"{tag} OK Success")
        if cmd == "GETQUOTAROOT":
            self.send('* QUOTAROOT "INBOX" ""')
            self.send('* QUOTA "" (STORAGE 1024 15728640)')
            return self.send(f"{tag} OK Success")
        if cmd == "CREATE":
            name = utf7_decode(str(args[0]))
            if name in st.folders():
                return self.send(f"{tag} NO [ALREADYEXISTS] Duplicate folder name (Failure)")
            st.user_labels.append(name)
            return self.send(f"{tag} OK Success")
        if cmd == "RENAME":
            old, new = utf7_decode(str(args[0])), utf7_decode(str(args[1]))
            st.user_labels[st.user_labels.index(old)] = new
            for m in st.msgs.values():
                if old in m["labels"]:
                    m["labels"].discard(old)
                    m["labels"].add(new)
            return self.send(f"{tag} OK Success")
        if cmd == "DELETE":
            name = utf7_decode(str(args[0]))
            st.user_labels.remove(name)
            for m in st.msgs.values():
                m["labels"].discard(name)
            return self.send(f"{tag} OK Success")
        if cmd == "APPEND":
            name = utf7_decode(str(args[0]))
            data = args[-1]
            flags = args[1] if isinstance(args[1], list) else []
            labels = {"\\Draft"} if name == "[Gmail]/Drafts" else ({"\\Inbox"} if name == "INBOX" else set())
            mid = st.add(data, labels=labels, flags=[f for f in flags if f != "\\Draft"])
            uid = st.uidmap(name).get(mid, 0)
            return self.send(f"{tag} OK [APPENDUID {st.uidvalidity} {uid}] (Success)")
        if cmd == "EXPUNGE":
            return self.expunge(tag, None)
        if cmd == "UID":
            sub, rest = str(args[0]).upper(), args[1:]
            if self.selected is None:
                return self.send(f"{tag} BAD No mailbox selected")
            umap = st.uidmap(self.selected)
            by_uid = {u: m for m, u in umap.items()}
            if sub == "SEARCH":
                uids = st.search(self.selected, rest)
                self.send("* SEARCH" + "".join(f" {u}" for u in uids))
                return self.send(f"{tag} OK SEARCH completed (Success)")
            uids = self.uid_set(str(rest[0]), by_uid)
            if sub == "FETCH":
                if st.fail_next_fetch:
                    st.fail_next_fetch -= 1
                    self.request.close()
                    return "BYE"
                items = rest[1] if isinstance(rest[1], list) else [rest[1]]
                for i, uid in enumerate(uids, 1):
                    self.fetch_one(i, uid, by_uid[uid], items)
                return self.send(f"{tag} OK Success")
            if sub == "STORE":
                op, value = str(rest[1]).upper(), rest[2] if isinstance(rest[2], list) else [rest[2]]
                for uid in uids:
                    m = st.msgs[by_uid[uid]]
                    target = m["labels"] if "X-GM-LABELS" in op else m["flags"]
                    vals = [utf7_decode(str(v)) for v in value]
                    if "X-GM-LABELS" in op:
                        for v in vals:
                            if v not in ("\\Inbox", "\\Important", "\\Starred", "\\Sent", "\\Draft") and v not in st.user_labels:
                                st.user_labels.append(v)
                    if op.startswith("+"):
                        target.update(vals)
                    elif op.startswith("-"):
                        target.difference_update(vals)
                    if "X-GM-LABELS" in op and "\\Starred" in vals:
                        (m["flags"].add if op.startswith("+") else m["flags"].discard)("\\Flagged")
                    if not op.endswith(".SILENT"):
                        self.send(f"* {uid} FETCH (UID {uid} FLAGS ({' '.join(sorted(m['flags']))}))")
                return self.send(f"{tag} OK Success")
            if sub in ("MOVE", "COPY"):
                dest = utf7_decode(str(rest[1]))
                if dest not in st.folders():
                    return self.send(f"{tag} NO [TRYCREATE] No folder {dest} (Failure)")
                for uid in uids:
                    mid = by_uid[uid]
                    if sub == "MOVE" and (self.selected == "INBOX" or self.selected in st.user_labels) and dest not in ("[Gmail]/Trash", "[Gmail]/Spam"):
                        st.remove_from(mid, self.selected)
                    st.place(mid, dest)
                return self.send(f"{tag} OK [COPYUID {st.uidvalidity} 1 1] (Success)")
            if sub == "EXPUNGE":
                return self.expunge(tag, set(uids))
            return self.send(f"{tag} BAD unknown UID command {sub}")
        return self.send(f"{tag} BAD Unknown command {cmd}")

    def expunge(self, tag, only):
        st = self.store
        umap = st.uidmap(self.selected)
        for mid, uid in sorted(umap.items(), key=lambda x: x[1]):
            if (only is None or uid in only) and mid in st.msgs and "\\Deleted" in st.msgs[mid]["flags"]:
                st.msgs[mid]["flags"].discard("\\Deleted")
                st.remove_from(mid, self.selected)
                self.send(f"* {uid} EXPUNGE")
        return self.send(f"{tag} OK Success")

    @staticmethod
    def uid_set(spec, by_uid):
        out = []
        for part in spec.split(","):
            if ":" in part:
                a, b = part.split(":")
                lo = int(a)
                hi = max(by_uid) if b == "*" and by_uid else int(b)
                out += [u for u in range(lo, hi + 1) if u in by_uid]
            elif int(part) in by_uid:
                out.append(int(part))
        return sorted(set(out))

    def fetch_one(self, seq, uid, mid, items):
        st = self.store
        m = st.msgs[mid]
        parts = []
        i = 0
        names = [str(x) if not isinstance(x, list) else x for x in items]
        while i < len(names):
            it = names[i]
            if isinstance(it, list):
                i += 1
                continue
            up = it.upper()
            if up == "UID":
                parts.append(f"UID {uid}".encode())
            elif up == "X-GM-MSGID":
                parts.append(f"X-GM-MSGID {mid}".encode())
            elif up == "X-GM-THRID":
                parts.append(f"X-GM-THRID {m['thrid']}".encode())
            elif up == "X-GM-LABELS":
                labs = []
                for label in sorted(m["labels"]):
                    labs.append(label if label.startswith("\\") else f'"{utf7_encode(label)}"')
                parts.append(("X-GM-LABELS (" + " ".join(labs) + ")").encode())
            elif up == "FLAGS":
                parts.append(("FLAGS (" + " ".join(sorted(m["flags"])) + ")").encode())
            elif up == "INTERNALDATE":
                parts.append(("INTERNALDATE " + imap_date(m["date"])).encode())
            elif up == "RFC822.SIZE":
                parts.append(f"RFC822.SIZE {len(m['raw'])}".encode())
            elif up.startswith("BODY.PEEK[HEADER.FIELDS"):
                want = [w.upper() for w in re.findall(r"[\w-]+", it.split("(", 1)[1])]
                head = m["raw"].split(b"\r\n\r\n", 1)[0].decode("utf-8", "surrogateescape")
                lines, keep = [], False
                for ln in head.split("\r\n"):
                    if ln[:1] in (" ", "\t"):
                        if keep:
                            lines.append(ln)
                        continue
                    keep = ln.split(":", 1)[0].upper() in want
                    if keep:
                        lines.append(ln)
                data = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8", "surrogateescape")
                parts.append(("BODY[HEADER.FIELDS (" + " ".join(want) + ")] ").encode() + lit(data))
            elif up.startswith("BODY.PEEK[TEXT]") or up.startswith("BODY.PEEK[]"):
                raw = m["raw"]
                data = raw.split(b"\r\n\r\n", 1)[1] if "TEXT" in up and b"\r\n\r\n" in raw else raw
                rng = re.search(r"<(\d+)\.(\d+)>", it)
                key = "BODY[TEXT]" if "TEXT" in up else "BODY[]"
                if rng:
                    a, n = int(rng.group(1)), int(rng.group(2))
                    data = data[a:a + n]
                    key += f"<{a}>"
                parts.append(key.encode() + b" " + lit(data))
            else:
                raise ValueError(f"unsupported fetch item {it}")
            i += 1
        self.wfile.write(f"* {seq} FETCH (".encode() + b" ".join(parts) + b")\r\n")
        self.wfile.flush()


class SMTPHandler(socketserver.StreamRequestHandler):
    store: Store = None

    def send(self, line):
        self.wfile.write(line.encode() + b"\r\n")
        self.wfile.flush()

    def handle(self):
        st = self.store
        self.send("220 smtp.gmail.com ESMTP fake")
        authed, mail_from, rcpts = False, None, []
        while True:
            line = self.rfile.readline()
            if not line:
                return
            text = line.decode().rstrip("\r\n")
            cmd = text.split(" ", 1)[0].upper()
            arg = text[len(cmd):].strip()
            if cmd in ("EHLO", "HELO"):
                self.send("250-smtp.gmail.com at your service")
                self.send("250-SIZE 35882577")
                self.send("250-AUTH LOGIN PLAIN XOAUTH2")
                self.send("250 8BITMIME")
            elif cmd == "AUTH":
                mech, _, initial = arg.partition(" ")
                if mech.upper() == "PLAIN":
                    raw = base64.b64decode(initial or "").decode()
                    _, user, pw = raw.split("\x00")
                    ok = user == ADDRESS and pw == APP_PASSWORD
                elif mech.upper() == "LOGIN":
                    self.send("334 VXNlcm5hbWU6")
                    user = base64.b64decode(self.rfile.readline().strip()).decode()
                    self.send("334 UGFzc3dvcmQ6")
                    pw = base64.b64decode(self.rfile.readline().strip()).decode()
                    ok = user == ADDRESS and pw == APP_PASSWORD
                else:
                    raw = base64.b64decode(initial or "").decode()
                    ok = raw == f"user={ADDRESS}\x01auth=Bearer {OAUTH_TOKEN}\x01\x01"
                if ok:
                    authed = True
                    self.send("235 2.7.0 Accepted")
                else:
                    self.send("535-5.7.8 Username and Password not accepted.")
                    self.send("535 5.7.8 https://support.google.com/mail/?p=BadCredentials")
            elif cmd == "MAIL":
                if not authed:
                    self.send("530 5.7.0 Authentication Required")
                    continue
                mail_from, rcpts = re.search(r"<([^>]*)>", arg).group(1), []
                self.send("250 2.1.0 OK")
            elif cmd == "RCPT":
                addr = re.search(r"<([^>]*)>", arg).group(1)
                if "refuse" in addr:
                    self.send("550 5.1.1 The email account that you tried to reach does not exist.")
                else:
                    rcpts.append(addr)
                    self.send("250 2.1.5 OK")
            elif cmd == "DATA":
                self.send("354 Go ahead")
                data = b""
                while True:
                    ln = self.rfile.readline()
                    if ln == b".\r\n":
                        break
                    data += ln[1:] if ln.startswith(b"..") else ln
                with st.lock:
                    st.sent.append((mail_from, list(rcpts), data))
                    st.add(data, labels={"\\Sent"}, flags={"\\Seen"})
                self.send("250 2.0.0 OK 1700000000 fake")
            elif cmd == "RSET":
                mail_from, rcpts = None, []
                self.send("250 2.1.5 Flushed")
            elif cmd == "NOOP":
                self.send("250 OK")
            elif cmd == "QUIT":
                self.send("221 2.0.0 closing connection")
                return
            else:
                self.send("502 5.5.1 Unrecognized command.")


class _TLSServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, handler, ctx):
        self.ctx = ctx
        super().__init__(("127.0.0.1", 0), handler)

    def get_request(self):
        sock, addr = super().get_request()
        return self.ctx.wrap_socket(sock, server_side=True), addr


class FakeGmail:
    def __init__(self, tmpdir: Path):
        self.cert = make_cert(Path(tmpdir))
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(self.cert, Path(tmpdir) / "key.pem")
        self.store = Store()
        imap_h = type("H", (IMAPHandler,), {"store": self.store})
        smtp_h = type("S", (SMTPHandler,), {"store": self.store})
        self.imap = _TLSServer(imap_h, ctx)
        self.smtp = _TLSServer(smtp_h, ctx)
        for srv in (self.imap, self.smtp):
            threading.Thread(target=srv.serve_forever, daemon=True).start()

    @property
    def imap_port(self):
        return self.imap.server_address[1]

    @property
    def smtp_port(self):
        return self.smtp.server_address[1]

    def close(self):
        for srv in (self.imap, self.smtp):
            srv.shutdown()
            srv.server_close()


class FakeGoogle:
    """Google's OAuth token and revoke endpoints, over HTTPS with the test certificate."""

    def __init__(self, cert: Path):
        import http.server
        import json
        from urllib.parse import parse_qs

        self.requests = []
        outer = self

        def id_token(email_addr):
            enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
            return f"{enc({'alg': 'RS256'})}.{enc({'email': email_addr, 'email_verified': True})}.sig"

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                outer.requests.append((self.path, form))
                status, body = 400, {"error": "invalid_request"}
                if self.path == "/token" and form.get("grant_type") == "authorization_code":
                    if form.get("client_secret") != "secret-xyz":
                        status, body = 401, {"error": "invalid_client"}
                    elif form.get("code") == "good-code":
                        status, body = 200, {"access_token": OAUTH_TOKEN, "expires_in": 3599, "refresh_token": "refresh-ok",
                                             "scope": "openid https://mail.google.com/ https://www.googleapis.com/auth/userinfo.email",
                                             "id_token": id_token(ADDRESS), "token_type": "Bearer"}
                    elif form.get("code") == "no-gmail-code":
                        status, body = 200, {"access_token": "x", "expires_in": 3599, "refresh_token": "r2", "scope": "openid email",
                                             "id_token": id_token(ADDRESS)}
                    else:
                        body = {"error": "invalid_grant"}
                elif self.path == "/token" and form.get("grant_type") == "refresh_token":
                    if form.get("refresh_token") == "refresh-ok":
                        status, body = 200, {"access_token": OAUTH_TOKEN, "expires_in": 3599, "scope": "https://mail.google.com/"}
                    else:
                        body = {"error": "invalid_grant", "error_description": "Token has been expired or revoked."}
                elif self.path == "/revoke":
                    status, body = 200, {}
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cert, Path(cert).with_name("key.pem"))
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"https://localhost:{self.httpd.server_address[1]}"

    def close(self):
        self.httpd.shutdown()
