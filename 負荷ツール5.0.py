from flask import Flask, jsonify, render_template_string, request
from threading import Thread, Event, Lock
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import requests
import time

app = Flask(__name__)

# サーバー側で強制する安全上限（ブラウザ側の変更では突破できない）

SAFETY_CAPS = {"workers": 500, "requests": 50000, "duration": 120}
REQUEST_TIMEOUT = (1, 1)

PRESETS = {
    "weak": {"label": "弱", "workers": 1, "requests": 20, "duration": 10,
             "description": "動作確認・ごく軽い負荷"},
    "medium": {"label": "中", "workers": 5, "requests": 100, "duration": 40,
               "description": "通常の検証向け"},
    "strong": {"label": "強", "workers": 200, "requests": 1000, "duration": 60,
               "description": "高負荷・管理下の検証環境向け"},
}

WEAPONS = {
    "hinoki": {"label": "ひのきのぼう", "workers": 1, "description": "軽く扱いやすい入門用の武器"},
    "steel": {"label": "はがねのけん", "workers": 5, "description": "安定した攻撃力を持つ標準的な剣"},
    "legend": {"label": "でんせつのけん", "workers": 200, "description": "多数の同時攻撃を可能にする伝説の剣"},
}

# JRPG風の「とくぎ」。技は総攻撃回数と継続時間を決定
SKILLS = {
    "quick": {"label": "こうげき", "workers": 1, "requests": 20, "duration": 10,
              "description": "小さく試す基本技"},
    "double": {"label": "はやぶさ斬り", "workers": 10, "requests": 150, "duration": 20,
               "description": "手数を増やす連続攻撃"},
    "flame": {"label": "かえん斬り", "workers": 30, "requests": 400, "duration": 30,
              "description": "中規模の負荷を継続して与える"},
    "thunder": {"label": "いなずま斬り", "workers": 80, "requests": 700, "duration": 45,
                "description": "多数の同時攻撃を行う"},
    "giga": {"label": "ギガスラッシュ", "workers": 200, "requests": 1000, "duration": 60,
             "description": "強力な一撃。管理下の検証環境専用"},
}

lock = Lock()
stop_event = Event()
running = False
success_count = 0
failure_count = 0
response_times = []
started_at = None
active_preset = "weak"
active_config = {"workers": 1, "requests": 20, "duration": 10}
active_target_label = "A"
active_skill_label = "こうげき"
active_weapon_label = "ひのきのぼう"
active_weapon_label = "ひのきのぼう"


HTML = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LOAD QUEST - 負荷テスト</title>
<style>
:root{color-scheme:dark;--bg:#101b2c;--panel:#1a2b43;--panel2:#243b59;--line:#526d8e;--text:#edf5ff;--muted:#b4c5dc;--gold:#8fc7ff;--blue:#83c5ff;--green:#72dfb0;--red:#ff8794}
*{box-sizing:border-box}body{margin:0;min-height:100vh;padding:30px 18px 48px;background:radial-gradient(ellipse at 50% -15%,#34415d 0,transparent 55%),var(--bg);color:var(--text);font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1060px;margin:auto}.top{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:22px}.brand{font-size:13px;letter-spacing:.22em;color:var(--gold);font-weight:800}.top h1{font-size:clamp(25px,4vw,36px);margin:4px 0}.subtitle{color:var(--muted);font-size:14px}.tag{border:1px solid #7e6a42;color:var(--gold);padding:8px 13px;border-radius:5px;font-size:12px;white-space:nowrap}
.panel{background:linear-gradient(145deg,rgba(34,43,61,.97),rgba(23,29,42,.98));border:1px solid var(--line);border-radius:13px;padding:21px;margin:17px 0;box-shadow:0 12px 32px #0003}.section-title{display:flex;align-items:center;gap:10px;font-size:18px;margin:0 0 5px}.section-title:before{content:"";width:4px;height:20px;background:var(--gold);border-radius:3px}.note{font-size:13px;color:var(--muted);line-height:1.7;margin:5px 0 17px}
.weapons{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:13px}.weapon{position:relative;display:flex;align-items:center;gap:12px;min-width:0;text-align:left;color:var(--text);background:#141a26;border:1px solid var(--line);border-radius:10px;padding:15px;cursor:pointer;transition:.18s}.weapon:hover{transform:translateY(-2px);border-color:#8190ad}.weapon.selected{border:2px solid var(--gold);background:linear-gradient(145deg,#3a3428,#20283a);box-shadow:0 0 0 3px #e9bd6218}.weapon:disabled{opacity:.5;cursor:not-allowed;transform:none}.weapon-icon{width:68px;height:82px;flex:none;display:grid;place-items:center;background:#0e1420;border-radius:8px}.weapon-icon svg{width:58px;height:72px;filter:drop-shadow(0 4px 5px #0008)}.skill-symbol{font-size:30px;color:var(--gold);text-shadow:0 0 14px #e9bd6270}.skill-symbol.large{font-size:64px}.skill-list{grid-template-columns:repeat(2,minmax(0,1fr))}.weapon-list{grid-template-columns:repeat(3,minmax(0,1fr))}.target-summary{font-size:12px;color:var(--muted);overflow-wrap:anywhere;padding-left:25px}.url-settings{margin-top:14px}.url-settings .field input{width:100%;padding:10px;border-radius:6px;border:1px solid #48556d;background:#0e1420;color:var(--text);font:inherit}.weapon-name{font-size:16px;font-weight:800;margin-bottom:5px}.weapon-desc{font-size:12px;color:var(--muted);line-height:1.5}.rank{font-size:10px;color:var(--gold);letter-spacing:.12em;margin-bottom:4px}.equipped{display:grid;grid-template-columns:160px 1fr;gap:22px;align-items:center;border:1px solid #66583c;background:linear-gradient(110deg,#29291f,#1b2434);border-radius:11px;padding:18px}.equipped-art{height:150px;display:grid;place-items:center;background:#111824;border:1px solid #4b4b40;border-radius:8px}.equipped-art svg{width:110px;height:130px;filter:drop-shadow(0 8px 8px #0009)}.eyebrow{font-size:11px;color:var(--gold);letter-spacing:.16em;font-weight:800}.equipped h3{font-size:24px;margin:5px 0 9px}.stats{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}.stat{font-size:12px;background:#111824;border:1px solid #3b465a;padding:7px 10px;border-radius:6px;color:#dce6fa}.actions{display:flex;gap:12px;flex-wrap:wrap;margin-top:16px}.btn{border:1px solid transparent;border-radius:8px;padding:13px 22px;font-size:15px;font-weight:800;cursor:pointer}.btn:disabled{opacity:.4;cursor:not-allowed}.attack{background:linear-gradient(#f1cb76,#c18a35);color:#241a0b;box-shadow:0 4px 0 #80551f}.stop{background:#542d37;border-color:#a64d5b;color:#ffe8eb}.status{display:flex;align-items:center;gap:9px;margin-top:17px;font-size:14px}.dot{width:10px;height:10px;border-radius:50%;background:#758096}.dot.running{background:var(--green);box-shadow:0 0 12px var(--green)}#message{color:var(--muted);font-size:13px;min-height:1.5em;margin:8px 0 0}
.target-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:14px}.target-option{display:block;border:1px solid #46536b;border-radius:9px;padding:13px;background:#111a25;cursor:pointer}.target-option:has(input:checked){border:2px solid var(--gold);background:#29291f}.target-head{display:flex;align-items:center;gap:9px;font-weight:800;margin-bottom:9px}.target-option input[type=radio]{accent-color:var(--gold)}.target-option input[type=url]{width:100%;padding:10px;border-radius:6px;border:1px solid #48556d;background:#0e1420;color:var(--text);font:inherit}.target-help{font-size:12px;color:var(--muted);margin-top:9px;line-height:1.6}.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:13px}.metric{background:#111a25;border:1px solid #354155;border-radius:8px;padding:12px}.metric-label{font-size:12px;color:var(--muted)}.metric-value{font-size:22px;font-weight:800;margin-top:5px;overflow-wrap:anywhere}.active-config{font-size:12px;color:var(--muted);margin:14px 0 0}
details{margin-top:15px;border:1px solid var(--line);border-radius:8px;padding:13px 15px;background:#151c29}summary{cursor:pointer;font-weight:700;color:#d7e0f2}.custom-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:14px}.field label{display:block;font-size:12px;color:var(--muted);margin-bottom:6px}.field input{width:100%;padding:10px;border-radius:6px;border:1px solid #48556d;background:#0e1420;color:var(--text);font:inherit}.custom-help{font-size:12px;color:var(--muted);line-height:1.6}.warning-box{border-left:3px solid var(--gold);padding:9px 12px;background:#2b281f;color:#d9c99f;font-size:12px;line-height:1.6;margin-top:15px;border-radius:4px}
@media(max-width:760px){.weapons{grid-template-columns:1fr}.skill-list{grid-template-columns:1fr}.weapon-list{grid-template-columns:1fr}.weapon{padding:11px}.weapon-icon{width:56px;height:66px}.weapon-icon svg{width:47px;height:58px}.equipped{grid-template-columns:110px 1fr;gap:13px}.equipped-art{height:125px}.equipped-art svg{width:85px;height:105px}.metrics{grid-template-columns:repeat(2,1fr)}}@media(max-width:460px){body{padding:18px 12px 35px}.top{align-items:flex-start}.tag{font-size:10px;padding:6px}.panel{padding:15px}.equipped{grid-template-columns:1fr}.equipped-art{height:110px}.equipped-art svg{height:95px}.target-grid{grid-template-columns:1fr}.custom-grid{grid-template-columns:1fr}}

/* --- Compact dashboard / theme support --- */
:root{
  --bg:#101b2c;--panel:#1a2b43;--panel2:#243b59;--line:#526d8e;
  --text:#edf5ff;--muted:#b4c5dc;--input:#122238;--card:#172840;
  --gold:#8fc7ff;--blue:#83c5ff;--green:#72dfb0;--red:#ff8794;
  color-scheme:dark;
}
body{padding:12px 16px 18px;background:radial-gradient(ellipse at 50% -15%,#34415d 0,transparent 55%),var(--bg)}
main{max-width:1380px;display:grid;grid-template-columns:minmax(0,1.04fr) minmax(0,.96fr);grid-template-areas:
"top top"
"weapons target"
"skills loadout"
"skills records";gap:10px 14px;align-items:start}
.top{grid-area:top;margin:0 0 2px;min-height:54px}
.top h1{font-size:clamp(21px,2.2vw,29px);margin:2px 0}
.top .subtitle{font-size:12px}
.top-actions{display:flex;align-items:center;gap:9px}
.theme-toggle{border:1px solid var(--line);border-radius:7px;padding:8px 11px;background:var(--panel2);color:var(--text);font:600 12px system-ui;cursor:pointer;white-space:nowrap}
.panel{margin:0;padding:12px 14px;border-radius:10px;box-shadow:0 5px 16px #0002;min-width:0}
main>section:nth-of-type(1){grid-area:weapons}
main>section:nth-of-type(2){grid-area:skills}
main>section:nth-of-type(3){grid-area:target}
main>section:nth-of-type(4){grid-area:loadout}
main>section:nth-of-type(5){grid-area:records}
.section-title{font-size:15px;margin:0 0 3px}
.section-title:before{height:16px}
.note{font-size:11px;line-height:1.4;margin:3px 0 9px}
.weapons{gap:8px}
.weapon{gap:8px;padding:9px;border-radius:8px}
.weapon-icon{width:43px;height:48px;border-radius:6px}
.skill-symbol{font-size:23px}
.weapon-name{font-size:13px;margin-bottom:2px}
.weapon-desc{font-size:10px;line-height:1.35}
.rank{font-size:8px;margin-bottom:2px}
.skill-list{grid-template-columns:repeat(2,minmax(0,1fr))}
.weapon-list{grid-template-columns:repeat(3,minmax(0,1fr))}
.skill-list .weapon{min-height:65px}
.target-grid{gap:8px;margin-top:8px}
.target-option{padding:9px;border-radius:7px}
.target-head{font-size:12px;margin-bottom:5px}
.target-summary{font-size:10px;padding-left:21px}
.url-settings{margin-top:8px}
.url-settings .field input,.field input,.target-option input[type=url]{padding:7px;font-size:12px}
details{margin-top:9px;padding:8px 10px;font-size:12px}
summary{font-size:12px}
.equipped{grid-template-columns:76px 1fr;gap:12px;padding:10px;border-radius:8px}
.equipped-art{height:78px}
.equipped-art svg{width:62px;height:70px}
.skill-symbol.large{font-size:38px}
.eyebrow{font-size:9px}
.equipped h3{font-size:17px;margin:2px 0 4px}
.equipped .subtitle{font-size:10px}
.stats{gap:5px;margin-top:7px}
.stat{font-size:10px;padding:5px 7px}
.actions{gap:8px;margin-top:10px}
.btn{padding:9px 14px;font-size:12px;border-radius:7px}
.status{margin-top:10px;font-size:12px}
#message{font-size:11px;margin:4px 0 0;min-height:1.2em}
.metrics{gap:7px;margin-top:8px}
.metric{padding:8px;border-radius:7px}
.metric-label{font-size:10px}
.metric-value{font-size:18px;margin-top:2px}
.active-config{font-size:10px;margin:8px 0 0}
.custom-grid{gap:7px;margin-top:8px}
.custom-grid .field label{font-size:10px}
.custom-help,.target-help{font-size:10px;line-height:1.4}
.warning-box{font-size:10px;padding:6px 9px;margin-top:8px}

/* Light palette */
body[data-theme="light"]{
  color-scheme:light;
  --bg:#eef2f7;--panel:#ffffff;--panel2:#f3f6fb;--line:#d4dce8;
  --text:#202b3b;--muted:#66758b;--input:#ffffff;--card:#f5f7fb;
  --gold:#9a6810;--blue:#2469ad;--green:#16845a;--red:#c43f4c;
  background:radial-gradient(ellipse at 50% -15%,#dce7f5 0,transparent 58%),var(--bg);
}
body[data-theme="light"] .panel{background:linear-gradient(145deg,#fff,#f8faff);box-shadow:0 5px 16px #24334a12}
body[data-theme="light"] .weapon,
body[data-theme="light"] .target-option,
body[data-theme="light"] .metric,
body[data-theme="light"] .details,
body[data-theme="light"] details{background:#f5f7fb;color:var(--text)}
body[data-theme="light"] .weapon.selected{background:linear-gradient(145deg,#fff5dc,#f1f5fb)}
body[data-theme="light"] .weapon-icon,
body[data-theme="light"] .equipped-art,
body[data-theme="light"] .stat{background:#edf1f7;color:#344257;border-color:#d6deea}
body[data-theme="light"] .equipped{background:linear-gradient(110deg,#fff8e8,#f1f5fb);border-color:#ddc994}
body[data-theme="light"] .field input,
body[data-theme="light"] .url-settings .field input,
body[data-theme="light"] .target-option input[type=url]{background:var(--input);color:var(--text);border-color:var(--line)}
body[data-theme="light"] .target-option:has(input:checked){background:#fff7e5}
body[data-theme="light"] .warning-box{background:#fff7e5;color:#72551d}
body[data-theme="light"] .theme-toggle{background:#fff;color:#344257}
body[data-theme="light"] .tag{border-color:#c8a85d}
body[data-theme="light"] .stop{background:#f9e8eb;color:#922d3b;border-color:#d99aa3}
body[data-theme="light"] .attack{box-shadow:0 3px 0 #b17a2d}
body[data-theme="light"] .skill-symbol{color:#9a6810;text-shadow:none}

@media(max-width:900px){
  main{grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:9px}
  .weapon-list{grid-template-columns:1fr}
  .weapon-icon{width:36px;height:40px}
  .skill-list{grid-template-columns:1fr}
}
@media(max-width:650px){
  body{padding:12px}
  main{display:flex;flex-direction:column}
  main>section{width:100%}
  .top{width:100%;align-items:flex-start}
  .top-actions{flex-direction:column;align-items:flex-end}
  .weapon-list,.skill-list{grid-template-columns:repeat(2,minmax(0,1fr))}
  .weapon{min-height:60px}
  .metrics{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media(min-width:901px) and (min-height:760px){
  main{min-height:calc(100vh - 30px);grid-template-rows:auto auto 1fr auto}
  main>section:nth-of-type(2){align-self:stretch}
}


/* --- Retro RPG / larger typography --- */
:root{
  --retro-ink:#f5f0d8;
  --retro-gold:#ffd45a;
  --retro-border:#8b7a50;
}
body{
  font-family:"MS Gothic","ＭＳ ゴシック","Cascadia Mono",Consolas,monospace;
  letter-spacing:.015em;
  image-rendering:pixelated;
}
main{gap:11px 15px}
.panel{
  border:2px solid var(--retro-border);
  border-radius:3px;
  box-shadow:4px 4px 0 #0006;
  background:linear-gradient(180deg,var(--panel),var(--bg));
}
.section-title{
  font-size:17px;
  letter-spacing:.06em;
  text-shadow:1px 1px 0 #0005;
}
.section-title:before{
  width:5px;height:19px;border-radius:0;
}
.note{font-size:13px;line-height:1.55}
.weapon{
  border:2px solid var(--line);
  border-radius:3px;
  box-shadow:2px 2px 0 #0005;
  padding:11px;
}
.weapon:hover{transform:translate(-1px,-1px)}
.weapon.selected{
  border:2px solid var(--gold);
  border-radius:3px;
  box-shadow:inset 0 0 0 2px #0002,3px 3px 0 #0006;
}
.weapon-icon{
  border:1px solid var(--line);
  border-radius:2px;
}
.rank{font-size:10px;letter-spacing:.08em}
.weapon-name{font-size:15px;line-height:1.35}
.weapon-desc{font-size:12px;line-height:1.45}
.target-option{
  border:2px solid var(--line);
  border-radius:3px;
}
.target-head{font-size:14px}
.target-summary{font-size:12px}
.equipped{
  border:2px solid var(--retro-border);
  border-radius:3px;
}
.equipped h3{font-size:19px}
.equipped .subtitle{font-size:12px;line-height:1.5}
.eyebrow{font-size:11px}
.stat{font-size:12px;border-radius:2px}
.btn{
  border:2px solid var(--retro-border);
  border-radius:3px;
  font-family:inherit;
  font-size:14px;
  letter-spacing:.03em;
  box-shadow:3px 3px 0 #0006;
}
.btn:active:not(:disabled){transform:translate(2px,2px);box-shadow:1px 1px 0 #0006}
.theme-toggle{
  border:2px solid var(--retro-border);
  border-radius:3px;
  font-family:inherit;
  font-size:13px;
  box-shadow:2px 2px 0 #0005;
}
.status{font-size:14px}
#message{font-size:13px;line-height:1.5}
summary{font-size:13px}
.custom-help,.target-help{font-size:12px;line-height:1.5}
.field label{font-size:12px}
.field input,.url-settings .field input,.target-option input[type=url]{
  border-radius:2px;font-family:inherit;font-size:13px;
  border-width:2px;
}
.metric{border:2px solid var(--line);border-radius:3px}
.metric-label{font-size:12px}
.metric-value{font-size:21px;font-family:inherit}
.active-config{font-size:12px;line-height:1.5}
.warning-box{font-size:12px;border-radius:2px;line-height:1.55}
.tag{border-radius:2px;font-family:inherit;letter-spacing:.08em}
.brand{font-family:inherit;letter-spacing:.16em}
.top h1{letter-spacing:.04em;text-shadow:2px 2px 0 #0005}
details{border-radius:3px;border-width:2px}
@media(max-width:900px){
  .weapon-name{font-size:14px}
  .note{font-size:12px}
}
@media(max-width:650px){
  .top h1{font-size:22px}
  .section-title{font-size:16px}
  .weapon-name{font-size:14px}
  .weapon-desc{font-size:11px}
  .metric-value{font-size:20px}
}
/* Light mode keeps the same 8-bit panel treatment */
body[data-theme="light"] .panel{
  border-color:#9a7b36;
  background:linear-gradient(180deg,#fffdf4,#f4eedb);
  box-shadow:4px 4px 0 #9a8a6b55;
}
body[data-theme="light"] .weapon,
body[data-theme="light"] .target-option,
body[data-theme="light"] .metric,
body[data-theme="light"] details{
  border-color:#b7a77f;
  box-shadow:2px 2px 0 #9a8a6b44;
}
body[data-theme="light"] .weapon.selected{
  border-color:#a87512;
  box-shadow:inset 0 0 0 2px #e7c66c55,3px 3px 0 #9a8a6b55;
}
body[data-theme="light"] .equipped{
  border-color:#b38b35;
  box-shadow:3px 3px 0 #9a8a6b44;
}
body[data-theme="light"] .btn,
body[data-theme="light"] .theme-toggle{
  border-color:#9a7b36;
  box-shadow:3px 3px 0 #9a8a6b55;
}


/* --- Adventurer guild dark palette: navy, blue and white --- */
body:not([data-theme="light"]){
  background:radial-gradient(ellipse at 50% -18%,#294a70 0,transparent 58%),#101b2c;
  color:#edf5ff;
}
body:not([data-theme="light"]) .panel{
  background:linear-gradient(180deg,#203650,#17283e);
  border-color:#6284aa;
  box-shadow:4px 4px 0 #07111f;
}
body:not([data-theme="light"]) .section-title:before{background:#8fc7ff}
body:not([data-theme="light"]) .weapon{
  background:#14263d;
  border-color:#526d8e;
  color:#edf5ff;
  box-shadow:2px 2px 0 #07111f;
}
body:not([data-theme="light"]) .weapon:hover{border-color:#a9d7ff}
body:not([data-theme="light"]) .weapon.selected{
  background:linear-gradient(145deg,#294b70,#1c3552);
  border-color:#a8d8ff;
  box-shadow:inset 0 0 0 2px #d8edff20,3px 3px 0 #07111f;
}
body:not([data-theme="light"]) .weapon-icon{
  background:#0f2035;
  border-color:#486789;
}
body:not([data-theme="light"]) .rank,
body:not([data-theme="light"]) .eyebrow{color:#a8d8ff}
body:not([data-theme="light"]) .skill-symbol{
  color:#d8edff;
  text-shadow:0 0 12px #83c5ff55;
}
body:not([data-theme="light"]) .equipped{
  background:linear-gradient(110deg,#203b59,#172b43);
  border-color:#7198c2;
}
body:not([data-theme="light"]) .equipped-art,
body:not([data-theme="light"]) .stat{
  background:#102239;
  border-color:#486789;
  color:#e5f1ff;
}
body:not([data-theme="light"]) .target-option,
body:not([data-theme="light"]) .metric,
body:not([data-theme="light"]) details{
  background:#14263d;
  border-color:#526d8e;
  color:#edf5ff;
}
body:not([data-theme="light"]) .target-option:has(input:checked){
  background:#203b59;
  border-color:#a8d8ff;
}
body:not([data-theme="light"]) .field input,
body:not([data-theme="light"]) .url-settings .field input,
body:not([data-theme="light"]) .target-option input[type=url]{
  background:#0f2035;
  color:#edf5ff;
  border-color:#526d8e;
}
body:not([data-theme="light"]) .btn{
  border-color:#91b9df;
  box-shadow:3px 3px 0 #07111f;
}
body:not([data-theme="light"]) .attack{
  background:linear-gradient(#c9e7ff,#6fa8d8);
  color:#102238;
  box-shadow:3px 3px 0 #07111f;
}
body:not([data-theme="light"]) .stop{
  background:#713d50;
  border-color:#c17d91;
  color:#fff0f4;
}
body:not([data-theme="light"]) .theme-toggle{
  background:#203b59;
  border-color:#7198c2;
  color:#edf5ff;
}
body:not([data-theme="light"]) .tag{
  border-color:#7198c2;
  color:#b9ddff;
}
body:not([data-theme="light"]) .warning-box{
  background:#203b59;
  border-left-color:#8fc7ff;
  color:#d8eaff;
}
body:not([data-theme="light"]) .dot.running{
  background:#72dfb0;
  box-shadow:0 0 12px #72dfb0;
}

</style>
</head>
<body><main>
<header class="top"><div><div class="brand">⚔ LOAD QUEST</div><h1>負荷テスト・冒険者ギルド</h1><div class="subtitle">武器を選択して、検証環境に負荷を与えよう。</div></div><div class="top-actions"><button type="button" class="theme-toggle" id="themeToggle" onclick="toggleTheme()" aria-label="テーマを切り替え">☀ ライト</button><div class="tag">LOCAL TEST EDITION</div></div></header>
<section class="panel"><h2 class="section-title">ぶき選択</h2><p class="note">剣を選択します。剣の種類によって同時攻撃数（Workers）が変わります。</p>
<div class="weapons weapon-list">
<button class="weapon selected" data-weapon="hinoki" onclick="selectWeapon('hinoki')"><span class="weapon-icon"><span class="skill-symbol">🪵</span></span><span><div class="rank">WEAPON I · STARTER</div><div class="weapon-name">ひのきのぼう</div><div class="weapon-desc">同時攻撃数：1</div></span></button>
<button class="weapon" data-weapon="steel" onclick="selectWeapon('steel')"><span class="weapon-icon"><span class="skill-symbol">🗡️</span></span><span><div class="rank">WEAPON II · STEEL</div><div class="weapon-name">はがねのけん</div><div class="weapon-desc">同時攻撃数：5</div></span></button>
<button class="weapon" data-weapon="legend" onclick="selectWeapon('legend')"><span class="weapon-icon"><span class="skill-symbol">⚔️</span></span><span><div class="rank">WEAPON III · LEGEND</div><div class="weapon-name">でんせつのけん</div><div class="weapon-desc">同時攻撃数：200</div></span></button>
</div></section>
<section class="panel"><h2 class="section-title">とくぎ選択</h2><p class="note">技を選択します。技によって総攻撃回数（Requests）と継続時間が変わります。</p>
<div class="weapons skill-list">
<button class="weapon selected" data-skill="quick" onclick="selectSkill('quick')"><span class="weapon-icon"><span class="skill-symbol">⚔</span></span><span><div class="rank">SKILL I · BASIC</div><div class="weapon-name">こうげき</div><div class="weapon-desc">総攻撃回数 20 · 10秒</div></span></button>
<button class="weapon" data-skill="double" onclick="selectSkill('double')"><span class="weapon-icon"><span class="skill-symbol">⚔⚔</span></span><span><div class="rank">SKILL II · RAPID</div><div class="weapon-name">はやぶさ斬り</div><div class="weapon-desc">総攻撃回数 150 · 20秒</div></span></button>
<button class="weapon" data-skill="flame" onclick="selectSkill('flame')"><span class="weapon-icon"><span class="skill-symbol">🔥</span></span><span><div class="rank">SKILL III · FIRE</div><div class="weapon-name">かえん斬り</div><div class="weapon-desc">総攻撃回数 400 · 30秒</div></span></button>
<button class="weapon" data-skill="thunder" onclick="selectSkill('thunder')"><span class="weapon-icon"><span class="skill-symbol">⚡</span></span><span><div class="rank">SKILL IV · THUNDER</div><div class="weapon-name">いなずま斬り</div><div class="weapon-desc">総攻撃回数 700 · 45秒</div></span></button>
<button class="weapon" data-skill="giga" onclick="selectSkill('giga')"><span class="weapon-icon"><span class="skill-symbol">✦</span></span><span><div class="rank">SKILL V · ULTIMATE</div><div class="weapon-name">ギガスラッシュ</div><div class="weapon-desc">総攻撃回数 1,000 · 60秒</div></span></button>
</div></section>
<section class="panel"><h2 class="section-title">ターゲット選択</h2><p class="note">攻撃対象を選択してください。接続先URLは「接続先を設定」を開くと編集できます。</p>
<div class="target-grid">
<label class="target-option"><div class="target-head"><input type="radio" name="targetSlot" value="A" checked onchange="selectTarget('A')"> <span>ターゲット A</span></div><div class="target-summary" id="targetASummary">URL未設定</div></label>
<label class="target-option"><div class="target-head"><input type="radio" name="targetSlot" value="B" onchange="selectTarget('B')"> <span>ターゲット B</span></div><div class="target-summary" id="targetBSummary">URL未設定</div></label>
</div>
<details class="url-settings"><summary>⚙ 接続先を設定（URL表示・編集）</summary>
<div class="target-grid">
<div class="field"><label for="targetA">ターゲット A の接続先URL</label><input id="targetA" type="url" placeholder="http://127.0.0.1:5000/health" autocomplete="url"></div>
<div class="field"><label for="targetB">ターゲット B の接続先URL</label><input id="targetB" type="url" placeholder="http://192.168.1.20:5000/health" autocomplete="url"></div>
</div><p class="target-help">http:// または https:// から始まるURLを入力してください。自分が管理する端末・検証環境だけを登録してください。</p>
</details></section>
<section class="panel"><h2 class="section-title">現在の装備・とくぎ</h2><div class="equipped"><div class="equipped-art" id="equippedArt"><div class="skill-symbol large">🗡️</div></div><div><div class="eyebrow">CURRENT LOADOUT</div><h3 id="equippedName">ひのきのぼう ＋ こうげき</h3><div id="equippedDesc" class="subtitle">剣と技はそれぞれ独立して選択できます。</div><div class="stats"><span class="stat" id="workerStat">同時攻撃数：1</span><span class="stat" id="requestStat">総攻撃回数：20</span><span class="stat" id="durationStat">継続時間：10秒</span></div></div></div>
<div class="actions"><button class="btn attack" id="start" onclick="control('start')">⚔ 攻撃（負荷テスト開始）</button><button class="btn stop" id="stop" onclick="control('stop')" disabled>■ 停止</button></div><div class="status"><span id="statusDot" class="dot"></span><strong id="statusText">待機中</strong></div><p id="message" role="status">武器を選んで「攻撃」を押してください。</p>
<details><summary>⚒ 作戦メニュー：剣・技の数値を個別調整</summary><p class="custom-help">剣の同時攻撃数と、技の総攻撃回数・継続時間を別々に調整できます。入力した側だけオリジナル設定になります。</p><div class="custom-grid"><div class="field"><label for="customWorkers">剣：同時攻撃数（Workers）</label><input id="customWorkers" type="number" min="1" max="500" step="1" value="3"></div><div class="field"><label for="customRequests">技：総攻撃回数（Requests）</label><input id="customRequests" type="number" min="1" max="50000" step="1" value="100"></div><div class="field"><label for="customDuration">技：継続時間（秒）</label><input id="customDuration" type="number" min="1" max="120" step="1" value="30"></div></div><p class="custom-help">剣の数値を編集するとオリジナルの剣、技側を編集するとオリジナル技として扱います。</p></details>
<div class="warning-box">⚠ 強ランクは同時実行数200です。接続先の性能や設定によっては大きな負荷が発生します。必ず自分が管理する検証環境で使用してください。</div>
</section>
<section class="panel"><h2 class="section-title">戦闘記録</h2><div class="metrics"><div class="metric"><div class="metric-label">成功数</div><div class="metric-value" id="success">0</div></div><div class="metric"><div class="metric-label">失敗数</div><div class="metric-value" id="failure">0</div></div><div class="metric"><div class="metric-label">平均応答時間</div><div class="metric-value" id="latency">-- ms</div></div><div class="metric"><div class="metric-label">経過時間</div><div class="metric-value" id="elapsed">0 秒</div></div></div><p class="active-config" id="activeConfig">現在の設定：ひのきのぼう</p></section>
</main>
<script>

function applyTheme(theme){
  document.body.dataset.theme=theme;
  const button=document.getElementById('themeToggle');
  if(button) button.textContent=theme==='light'?'☾ ダーク':'☀ ライト';
  try{localStorage.setItem('loadQuestTheme',theme);}catch(error){}
}
function toggleTheme(){
  applyTheme(document.body.dataset.theme==='light'?'dark':'light');
}
(function initTheme(){
  let theme='dark';
  try{theme=localStorage.getItem('loadQuestTheme')||'dark';}catch(error){}
  applyTheme(theme==='light'?'light':'dark');
})();

const weapons={
hinoki:{name:'ひのきのぼう',workers:1,desc:'軽く扱いやすい入門用の武器',icon:'🪵'},
steel:{name:'はがねのけん',workers:5,desc:'安定した攻撃力を持つ標準的な剣',icon:'🗡️'},
legend:{name:'でんせつのけん',workers:200,desc:'多数の同時攻撃を可能にする伝説の剣',icon:'⚔️'}
};
const skills={
quick:{name:'こうげき',desc:'小さく試す基本技',requests:20,duration:10,icon:'⚔'},
double:{name:'はやぶさ斬り',desc:'手数を増やす連続攻撃',requests:150,duration:20,icon:'⚔⚔'},
flame:{name:'かえん斬り',desc:'中規模の負荷を継続して与える',requests:400,duration:30,icon:'🔥'},
thunder:{name:'いなずま斬り',desc:'多数の攻撃を連続して行う',requests:700,duration:45,icon:'⚡'},
giga:{name:'ギガスラッシュ',desc:'強力な一撃。管理下の検証環境専用',requests:1000,duration:60,icon:'✦'}
};
let selectedWeapon='hinoki',selectedSkill='quick',selectedTarget='A';
let customWeapon=false,customTechnique=false;
function selectTarget(slot){selectedTarget=slot;document.getElementById('message').textContent='ターゲット '+slot+' を選択しました。';}
function updateTargetSummary(){for(const slot of ['A','B']){const v=document.getElementById('target'+slot).value.trim();document.getElementById('target'+slot+'Summary').textContent=v||'URL未設定';}}
for(const slot of ['A','B'])document.getElementById('target'+slot).addEventListener('input',updateTargetSummary);
function renderLoadout(){
 const w=weapons[selectedWeapon],s=skills[selectedSkill];
 const workers=customWeapon?Number(document.getElementById('customWorkers').value):w.workers;
 const requests=customTechnique?Number(document.getElementById('customRequests').value):s.requests;
 const duration=customTechnique?Number(document.getElementById('customDuration').value):s.duration;
 document.querySelectorAll('[data-weapon]').forEach(el=>el.classList.toggle('selected',!customWeapon&&el.dataset.weapon===selectedWeapon));
 document.querySelectorAll('[data-skill]').forEach(el=>el.classList.toggle('selected',!customTechnique&&el.dataset.skill===selectedSkill));
 document.getElementById('equippedArt').innerHTML='<div class="skill-symbol large">'+(customWeapon?'⚒':w.icon)+' '+(customTechnique?s.icon:'')+'</div>';
 document.getElementById('equippedName').textContent=(customWeapon?'オリジナルの剣':w.name)+' ＋ '+(customTechnique?'オリジナル技':s.name);
 document.getElementById('equippedDesc').textContent=(customWeapon?'剣の攻撃数を個別設定':w.desc)+' ／ '+(customTechnique?'技の回数・時間を個別設定':s.desc);
 document.getElementById('workerStat').textContent='同時攻撃数：'+workers;
 document.getElementById('requestStat').textContent='総攻撃回数：'+requests.toLocaleString();
 document.getElementById('durationStat').textContent='継続時間：'+duration+'秒';
}
function selectWeapon(key){selectedWeapon=key;customWeapon=false;renderLoadout();document.getElementById('message').textContent=weapons[key].name+'を装備しました。';}
function selectSkill(key){selectedSkill=key;customTechnique=false;renderLoadout();document.getElementById('message').textContent=skills[key].name+'を選択しました。';}
document.getElementById('customWorkers').addEventListener('input',()=>{customWeapon=true;renderLoadout();});
for(const id of ['customRequests','customDuration'])document.getElementById(id).addEventListener('input',()=>{customTechnique=true;renderLoadout();});
updateTargetSummary();renderLoadout();
async function control(action){const start=document.getElementById('start'),stop=document.getElementById('stop');start.disabled=true;stop.disabled=true;try{const options={method:'POST',headers:{'Content-Type':'application/json'}};if(action==='start'){const targetUrl=document.getElementById('target'+selectedTarget).value.trim();if(!targetUrl){document.getElementById('message').textContent='対象 '+selectedTarget+' のURLを入力してください。';start.disabled=false;return;}try{const parsed=new URL(targetUrl);if(!['http:','https:'].includes(parsed.protocol)||!parsed.hostname)throw new Error('invalid URL');}catch(error){document.getElementById('message').textContent='有効な http:// または https:// のURLを入力してください。';start.disabled=false;return;}const payload={weapon:selectedWeapon,skill:selectedSkill,custom_weapon:customWeapon,custom_technique:customTechnique,target_url:targetUrl,target_label:selectedTarget};if(customWeapon)payload.workers=Number(document.getElementById('customWorkers').value);if(customTechnique){payload.requests=Number(document.getElementById('customRequests').value);payload.duration=Number(document.getElementById('customDuration').value);}const limits={workers:[1,500],requests:[1,50000],duration:[1,120]};for(const [key,[min,max]] of Object.entries(limits)){if(payload[key]!==undefined&&(!Number.isInteger(payload[key])||payload[key]<min||payload[key]>max)){document.getElementById('message').textContent='作戦メニューの数値が範囲外です。';start.disabled=false;return;}}options.body=JSON.stringify(payload);}const response=await fetch('/api/'+action,options);const data=await response.json();document.getElementById('message').textContent=data.message;}catch(error){document.getElementById('message').textContent='通信エラーが発生しました。';}await update();}
async function update(){try{const response=await fetch('/api/status'),data=await response.json();document.getElementById('success').textContent=data.success.toLocaleString();document.getElementById('failure').textContent=data.failure.toLocaleString();document.getElementById('latency').textContent=data.avg_ms===null?'-- ms':data.avg_ms.toFixed(1)+' ms';document.getElementById('elapsed').textContent=data.elapsed+' 秒';document.getElementById('start').disabled=data.running;document.getElementById('stop').disabled=!data.running;document.getElementById('statusText').textContent=data.running?'テスト実行中':'待機中';document.getElementById('statusDot').classList.toggle('running',data.running);document.getElementById('activeConfig').textContent='実行中：'+data.weapon+' ＋ '+data.skill+' · 対象 '+data.target_label+'（同時攻撃 '+data.config.workers+' / 総攻撃 '+data.config.requests.toLocaleString()+' 回 / '+data.config.duration+' 秒）';}catch(error){}}
update();setInterval(update,1000);
</script></body></html>"""


@app.route("/")
def index():
    return render_template_string(HTML)


@app.route("/health")
def health():
    value = sum(range(200000))
    return jsonify(ok=True, value=value)


def send_one_request(target_url):
    global success_count, failure_count, response_times
    if stop_event.is_set():
        return

    started = time.perf_counter()
    try:
        response = requests.get(target_url, timeout=REQUEST_TIMEOUT)
        elapsed_ms = (time.perf_counter() - started) * 1000
        with lock:
            if response.ok:
                success_count += 1
            else:
                failure_count += 1
            response_times.append(elapsed_ms)
    except requests.RequestException:
        with lock:
            failure_count += 1


def run_test(config, target_url):
    global running
    deadline = time.monotonic() + config["duration"]
    try:
        with ThreadPoolExecutor(max_workers=config["workers"]) as pool:
            pending = set()
            submitted = 0
            while (not stop_event.is_set()
                   and time.monotonic() < deadline
                   and submitted < config["requests"]):
                if len(pending) >= config["workers"]:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for future in done:
                        future.result()
                    continue
                pending.add(pool.submit(send_one_request, target_url))
                submitted += 1

            for future in pending:
                future.result()
    finally:
        with lock:
            running = False


@app.route("/api/start", methods=["POST"])
def start():
    global running, success_count, failure_count
    global response_times, started_at, active_preset, active_config, active_target_label

    payload = request.get_json(silent=True) or {}
    target_url = str(payload.get("target_url", "")).strip()
    target_label = payload.get("target_label", "A")
    from urllib.parse import urlparse
    parsed_target = urlparse(target_url)
    if target_label not in ("A", "B") or parsed_target.scheme not in ("http", "https") or not parsed_target.netloc:
        return jsonify(message="攻撃対象A/BのURLを正しく入力してください（http/https）。"), 400

    weapon_key = payload.get("weapon", "hinoki")
    skill_key = payload.get("skill", "quick")
    if weapon_key not in WEAPONS or skill_key not in SKILLS:
        return jsonify(message="剣または技の選択が無効です。"), 400

    weapon = WEAPONS[weapon_key]
    skill = SKILLS[skill_key]
    try:
        workers = int(payload.get("workers", weapon["workers"])) if payload.get("custom_weapon") else weapon["workers"]
        requests_count = int(payload.get("requests", skill["requests"])) if payload.get("custom_technique") else skill["requests"]
        duration = int(payload.get("duration", skill["duration"])) if payload.get("custom_technique") else skill["duration"]
    except (TypeError, ValueError):
        return jsonify(message="作戦メニューの数値は整数で入力してください。"), 400

    config = {"workers": workers, "requests": requests_count, "duration": duration}
    for key, value in config.items():
        if value < 1 or value > SAFETY_CAPS[key]:
            return jsonify(message=f"{key} の設定値が安全上限の範囲外です。"), 400

    active_weapon_name = "オリジナルの剣" if payload.get("custom_weapon") else weapon["label"]
    active_skill_name = "オリジナル技" if payload.get("custom_technique") else skill["label"]
    selected_label = f"{active_weapon_name}＋{active_skill_name}"

    with lock:
        if running:
            return jsonify(message="すでに実行中です。"), 409
        stop_event.clear()
        success_count = 0
        failure_count = 0
        response_times = []
        started_at = time.monotonic()
        active_preset = "independent_selection"
        active_config = config.copy()
        active_target_label = target_label
        active_skill_label = active_skill_name
        active_weapon_label = active_weapon_name
        running = True
        Thread(target=run_test, args=(config, target_url), daemon=True).start()

    return jsonify(message=f"負荷テストを「{selected_label}」で開始しました。")


@app.route("/api/stop", methods=["POST"])
def stop():
    with lock:
        if not running:
            return jsonify(message="テストは停止しています。")
    stop_event.set()
    return jsonify(message="停止要求を送信しました。実行中の通信が終了すると停止します。")


@app.route("/api/status")
def status():
    with lock:
        running_now = running
        successes = success_count
        failures = failure_count
        times = list(response_times)
        start_time = started_at
        preset_key = active_preset
        config = active_config.copy()
        target_label = active_target_label

    elapsed = int(time.monotonic() - start_time) if start_time is not None else 0
    avg_ms = sum(times) / len(times) if times else None
    return jsonify(
        running=running_now,
        status="実行中" if running_now else "停止中",
        preset=preset_key,
        config=config,
        success=successes,
        failure=failures,
        avg_ms=avg_ms,
        elapsed=elapsed,
        target_label=target_label,
        skill=active_skill_label,
        weapon=active_weapon_label,
    )


if __name__ == "__main__":
    # LANへ意図せず公開しないよう、ローカルPCからのみ接続可能にします。
    app.run(host="192.168.204.141", port=5000, debug=False, threaded=True)
