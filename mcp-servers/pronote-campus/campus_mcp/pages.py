"""Pages shown during sign-in. French, no external assets, strict CSP with a nonce."""

from __future__ import annotations

from html import escape

CSS = """
:root{--bg:#f5f6f8;--card:#fff;--ink:#14202b;--mute:#5a6775;--line:#dce1e7;--acc:#00627a;--acc-ink:#fff;--err:#b3261e;--errbg:#fdecea}
@media (prefers-color-scheme:dark){:root{--bg:#0e1419;--card:#161e25;--ink:#e7edf2;--mute:#9aa7b3;--line:#29343e;--acc:#4bb3cc;--acc-ink:#04141a;--err:#ffb4ab;--errbg:#3a1714}}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
main{max-width:600px;margin:40px auto;padding:0 16px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:28px}
h1{font-size:22px;margin:0 0 4px}p.sub{color:var(--mute);margin:0 0 18px}ol{padding-left:20px;margin:0 0 16px}li{margin:6px 0}
label{display:block;font-weight:600;margin:14px 0 6px}
input[type=url]{width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font:inherit}
.btn{display:inline-block;padding:11px 18px;border-radius:8px;border:1px solid var(--acc);background:var(--acc);color:var(--acc-ink);font:inherit;font-weight:600;cursor:pointer;text-decoration:none}
.btn.ghost{background:none;color:var(--acc)}.row{display:flex;gap:10px;flex-wrap:wrap;margin-top:18px}.row.first{margin:0 0 6px}
.err{background:var(--errbg);color:var(--err);padding:10px 12px;border-radius:8px;margin-bottom:16px}
.who{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px 12px;margin-bottom:16px}
.note{color:var(--mute);font-size:13px;margin-top:18px}
"""
JS = """document.querySelectorAll('form').forEach(f=>f.addEventListener('submit',()=>{const b=f.querySelector('button[type=submit]');if(b){b.disabled=true;b.textContent='Vérification…';}}));"""


def shell(title: str, body: str, nonce: str) -> str:
    return (f'<!doctype html><html lang="fr"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>'
            f'<style nonce="{nonce}">{CSS}</style></head><body><main><div class="card">{body}</div></main>'
            f'<script nonce="{nonce}">{JS}</script></body></html>')


def message(title: str, text: str, nonce: str) -> str:
    return shell(title, f"<h1>{escape(title)}</h1><p class='sub'>{escape(text)}</p>", nonce)


def ical_step(pid: str, name: str, school: str, campus_url: str, error: str, nonce: str) -> str:
    err = f'<div class="err" role="alert">{escape(error)}</div>' if error else ""
    return shell("Connecter votre emploi du temps", f"""
<h1>Dernière étape : votre emploi du temps</h1>
<p class="sub">{escape(school)}. Cette étape n'est demandée qu'une fois.</p>
<div class="who">Connecté(e) avec le compte universitaire de <b>{escape(name)}</b>.</div>
{err}
<ol>
<li>Ouvrez PRONOTE Campus (HYPERPLANNING) et allez dans votre <b>emploi du temps</b>.</li>
<li>Cliquez sur l'icône <b>iCal</b> (export / abonnement au calendrier) et copiez le lien proposé.</li>
<li>Collez-le ci-dessous.</li>
</ol>
<div class="row first"><a class="btn ghost" href="{escape(campus_url)}" target="_blank" rel="noopener">Ouvrir PRONOTE Campus ↗</a></div>
<form method="post" action="/ical">
<input type="hidden" name="req" value="{escape(pid)}">
<label for="ical">Lien iCal de votre emploi du temps</label>
<input type="url" id="ical" name="ical_url" required placeholder="https://…/hp/Telechargements/ical/…ics?…" autocomplete="off">
<div class="row"><button class="btn" type="submit">Terminer la connexion</button></div>
</form>
<p class="note">Ce lien donne accès à votre seul emploi du temps, en lecture. Il est conservé chiffré et sert
uniquement à répondre à vos questions dans EveGPT. Vous pouvez le retirer à tout moment en déconnectant le connecteur.</p>
""", nonce)
