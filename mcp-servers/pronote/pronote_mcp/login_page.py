"""The page people see when Open WebUI sends them to connect Pronote. French, no external assets."""

from __future__ import annotations

from html import escape

from .config import Settings

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#16202a;--mute:#5b6875;--line:#dde2e8;--acc:#1f6f5c;--acc-ink:#fff;--err:#b3261e;--errbg:#fdecea}
@media (prefers-color-scheme:dark){:root{--bg:#0f1418;--card:#171e24;--ink:#e8edf1;--mute:#9aa7b2;--line:#2a343d;--acc:#4fb79a;--acc-ink:#06130f;--err:#ffb4ab;--errbg:#3a1714}}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}
main{max-width:560px;margin:40px auto;padding:0 16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:28px}
h1{font-size:22px;margin:0 0 4px}p.sub{color:var(--mute);margin:0 0 20px}
.tabs{display:flex;gap:6px;border-bottom:1px solid var(--line);margin-bottom:20px;flex-wrap:wrap}
.tabs button{background:none;border:0;border-bottom:2px solid transparent;padding:10px 12px;font:inherit;color:var(--mute);cursor:pointer}
.tabs button[aria-selected=true]{color:var(--ink);border-color:var(--acc);font-weight:600}
.panel[hidden]{display:none}
ol{padding-left:20px;margin:0 0 16px}li{margin:6px 0}
label{display:block;font-weight:600;margin:14px 0 6px}
input[type=text],input[type=password],select{width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font:inherit}
.drop{border:2px dashed var(--line);border-radius:10px;padding:22px;text-align:center;color:var(--mute);cursor:pointer}
.drop.over{border-color:var(--acc)}.drop img{max-width:180px;max-height:180px;display:block;margin:0 auto 8px;border-radius:6px}
.btn{display:inline-block;padding:11px 18px;border-radius:8px;border:1px solid var(--acc);background:var(--acc);color:var(--acc-ink);font:inherit;font-weight:600;cursor:pointer;text-decoration:none}
.row.first{margin:0 0 16px}.btn.ghost{background:none;color:var(--acc)}.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:18px}
.err{background:var(--errbg);color:var(--err);padding:10px 12px;border-radius:8px;margin-bottom:16px}
.note{color:var(--mute);font-size:13px;margin-top:18px}.pin{letter-spacing:.4em;font-size:20px;max-width:150px;text-align:center}
details{margin-top:12px;color:var(--mute)}summary{cursor:pointer}
"""

JS = """
const tabs=[...document.querySelectorAll('.tabs button')];
function show(id){tabs.forEach(b=>{const on=b.dataset.tab===id;b.setAttribute('aria-selected',on);document.getElementById('p-'+b.dataset.tab).hidden=!on;});}
tabs.forEach(b=>b.addEventListener('click',()=>show(b.dataset.tab)));
const drop=document.getElementById('drop'),file=document.getElementById('qr_image');
if(drop&&file){
 const preview=f=>{const r=new FileReader();r.onload=e=>{drop.innerHTML='<img alt="">'+'<span>Image prête. Cliquez pour en choisir une autre.</span>';drop.querySelector('img').src=e.target.result;};r.readAsDataURL(f);};
 const set=f=>{const dt=new DataTransfer();dt.items.add(f);file.files=dt.files;preview(f);};
 drop.addEventListener('click',()=>file.click());
 drop.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();file.click();}});
 file.addEventListener('change',()=>file.files[0]&&preview(file.files[0]));
 ['dragover','dragenter'].forEach(t=>drop.addEventListener(t,e=>{e.preventDefault();drop.classList.add('over');}));
 ['dragleave','drop'].forEach(t=>drop.addEventListener(t,e=>{e.preventDefault();drop.classList.remove('over');}));
 drop.addEventListener('drop',e=>{const f=e.dataTransfer.files[0];if(f)set(f);});
 document.addEventListener('paste',e=>{const it=[...e.clipboardData.items].find(i=>i.type.startsWith('image/'));if(it){set(it.getAsFile());show('qrcode');}});
}
document.querySelectorAll('form').forEach(f=>f.addEventListener('submit',()=>{const b=f.querySelector('button[type=submit]');if(b){b.disabled=true;b.textContent='Connexion…';}}));
"""

SPACES = [("eleve", "Élève"), ("parent", "Parent"), ("professeur", "Professeur"), ("viescolaire", "Vie scolaire")]


def _shell(title: str, body: str, nonce: str = "") -> str:
    style = f'<style nonce="{nonce}">{CSS}</style>' if nonce else f"<style>{CSS}</style>"
    return (f'<!doctype html><html lang="fr"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>'
            f'{style}</head><body><main><div class="card">{body}</div></main></body></html>')


def render_message(title: str, text: str) -> str:
    return _shell(title, f"<h1>{escape(title)}</h1><p class='sub'>{escape(text)}</p>")


def _password_form(pid: str, method: str, intro: str, user_label: str) -> str:
    options = "".join(f'<option value="{v}">{label}</option>' for v, label in SPACES)
    return f"""
<form method="post" action="/login" autocomplete="off">
<input type="hidden" name="req" value="{pid}"><input type="hidden" name="method" value="{method}">
<p>{intro}</p>
<label for="space-{method}">Espace</label><select id="space-{method}" name="space" required>{options}</select>
<label for="u-{method}">{user_label}</label><input type="text" id="u-{method}" name="username" required autocapitalize="none">
<label for="pw-{method}">Mot de passe</label><input type="password" id="pw-{method}" name="password" required>
<details><summary>Double authentification Pronote</summary>
<label for="ap-{method}">Code PIN Pronote</label><input type="password" id="ap-{method}" name="account_pin" inputmode="numeric"></details>
<div class="row"><button class="btn" type="submit">Se connecter</button></div>
<p class="note">Le mot de passe sert une seule fois : il est échangé contre un jeton d'application mobile, puis oublié.</p>
</form>"""


def render_login(settings: Settings, pid: str, error: str, tab: str, nonce: str) -> str:
    pid = escape(pid)
    methods = settings.login_methods
    tab = tab if tab in methods else methods[0]
    school = escape(settings.school_name or "votre établissement")
    pronote_link = escape(settings.pronote_url or "#")
    methods = [m for m in methods if m in ("qrcode", "password", "ent")]
    labels = {"qrcode": "Via Pronote (recommandé)", "password": "Identifiant Pronote", "ent": "ENT"}
    buttons = "".join(
        f'<button type="button" data-tab="{m}" aria-selected="{str(m == tab).lower()}">{labels[m]}</button>'
        for m in methods)
    panels: dict[str, str] = {}
    if "qrcode" in methods:
        panels["qrcode"] = (f"""
<form method="post" action="/login" enctype="multipart/form-data">
<input type="hidden" name="req" value="{pid}"><input type="hidden" name="method" value="qrcode">
<ol>
<li>Ouvrez Pronote et connectez-vous comme d'habitude (ENT, ÉduConnect ou identifiant Pronote).</li>
<li>Cliquez sur l'icône <b>QR code</b> en haut de la page (accès à l'application mobile) et choisissez un code à 4 chiffres.</li>
<li>Faites une capture du QR code et collez-la ici (Ctrl+V), ou déposez l'image.</li>
</ol>
<div class="row first"><a class="btn ghost" href="{pronote_link}" target="_blank" rel="noopener">Ouvrir Pronote ↗</a></div>
<input type="file" id="qr_image" name="qr_image" accept="image/*" hidden>
<div class="drop" id="drop" role="button" tabindex="0">Collez, déposez ou cliquez pour choisir la capture du QR code</div>
<label for="pin">Code à 4 chiffres choisi dans Pronote</label>
<input class="pin" type="text" id="pin" name="pin" inputmode="numeric" pattern="[0-9]{{4}}" maxlength="4" required>
<details><summary>Double authentification Pronote</summary>
<label for="ap-qr">Code PIN Pronote</label><input type="password" id="ap-qr" name="account_pin" inputmode="numeric"></details>
<div class="row"><button class="btn" type="submit">Connecter Pronote</button></div>
<p class="note">Votre mot de passe n'est jamais saisi ici. Le QR code est valable 10 minutes.</p>
</form>""")
    if "password" in methods:
        panels["password"] = (_password_form(pid, "password", "Pour un compte Pronote avec identifiant et mot de passe propres.",
                                     "Identifiant Pronote"))
    if "ent" in methods:
        panels["ent"] = (_password_form(pid, "ent", "Avec vos identifiants de l'ENT de l'établissement.",
                                     "Identifiant ENT"))
    body = "".join(
        f'<section class="panel" id="p-{m}"{"" if m == tab else " hidden"}>{p}</section>'
        for m, p in ((m, panels[m]) for m in methods))
    err = f'<div class="err" role="alert">{escape(error)}</div>' if error else ""
    html = f"""<h1>Connecter Pronote</h1>
<p class="sub">Pour que l'assistant d'Open WebUI puisse lire votre Pronote ({school}).</p>
{err}<div class="tabs" role="tablist">{buttons}</div>{body}
<p class="note">Vous pourrez retirer cet accès à tout moment depuis Open WebUI. L'assistant n'agit qu'avec les droits de votre compte.</p>
<script nonce="{nonce}">{JS}</script>"""
    return _shell("Connecter Pronote", html, nonce)
