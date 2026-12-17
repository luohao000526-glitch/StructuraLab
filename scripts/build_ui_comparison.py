"""Create a self-contained, offline before/after viewer from real Edge screenshots."""
import argparse
import base64
import json
from pathlib import Path
from struct import unpack

TEMPLATE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>StructuraLab · 界面改版对照</title><style>
:root{color-scheme:light;font:16px/1.5 system-ui,"Microsoft YaHei",sans-serif;color:#192a41;background:#f6f4ee}
*{box-sizing:border-box}body{max-width:1080px;margin:auto;padding:clamp(12px,3vw,36px)}
header{border-top:5px solid #23469b}h1{margin:.5em 0 0;font-size:clamp(24px,4vw,42px)}p{margin:.4em 0 .8em;color:#405069}
.tools{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin:12px 0}
button,select,input{font:inherit}select,button{min-height:44px;background:#fff;border:1px solid #7e8995;color:#162d50;padding:6px 10px;border-radius:4px}
button:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid #2256bf;outline-offset:2px}
#frame{position:relative;margin:auto;max-width:100%;border:1px solid #9da7b1;background:#fff;line-height:0}
img{display:block;width:100%;height:auto}#over{position:absolute;inset:0;clip-path:inset(0 0 0 var(--cut))}#line{position:absolute;top:0;bottom:0;left:var(--cut);width:2px;background:#c94c1f;pointer-events:none}
.slide{display:flex;gap:10px;align-items:center;justify-content:center;padding-block:10px}.slide input{width:min(50%,440px);height:32px;accent-color:#2456a6}label{font-weight:600}output{min-width:3em}footer{font-size:13px;color:#425068;text-align:center}
</style><header><h1>StructuraLab 界面改版对照</h1><p>对照同一视口中的真实工作台截图。拖动分界线下方的滑块，或用键盘方向键调整；截图本身不执行科研任务。</p></header>
<div class="tools"><label for="scene">查看页面</label><select id="scene"></select><button id="old">只看旧版</button><button id="split">并排对照</button><button id="fresh">只看新版</button></div>
<div id="frame"><img id="before" alt=""><div id="over"><img id="after" alt=""></div><i id="line"></i></div>
<div class="slide"><label for="range">旧版占比</label><input id="range" type="range" value="50" min="0" max="100"><output id="out" for="range">50%</output></div>
<footer>左侧 · 0.7.0-r1　｜　右侧 · 0.7.0-r2　·　本地离线预览</footer>
<script type="application/json" id="imgs">__DATA__</script><script>
const $=id=>document.getElementById(id);const scenes=JSON.parse($('imgs').textContent);
for(const item of scenes){const opt=document.createElement('option');opt.textContent=item.label;opt.value=item.name;$('scene').append(opt);}
function scene(){const item=scenes.find(s=>s.name===$('scene').value);$('frame').style.width=item.width+'px';$('before').src=item.before;$('after').src=item.after;$('before').alt='旧版：'+item.label;$('after').alt='新版：'+item.label;}
function cut(n){$('range').value=n;$('out').value=n+'%';$('frame').style.setProperty('--cut',n+'%');}
$('scene').onchange=scene;$('range').oninput=e=>cut(e.target.value);$('old').onclick=()=>cut(100);$('split').onclick=()=>cut(50);$('fresh').onclick=()=>cut(0);scene();cut(50);
</script></html>"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("captures", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    entries = []
    for name, label in (("home", "工作台首页 · 桌面"), ("dark", "工作台首页 · 深色"), ("tools", "工具中心 · 桌面"), ("mobile", "工作台首页 · 手机"), ("mobile-tools", "工具中心 · 手机")):
        entry = {"name": name, "label": label}
        for side in ("before", "after"):
            blob = (args.captures / f"{side}-{name}.png").read_bytes()
            assert blob[:8] == b"\x89PNG\r\n\x1a\n"
            dims = unpack(">II", blob[16:24])
            if side == "after":
                assert dims == (entry["width"], entry["height"])
            entry["width"], entry["height"] = dims
            entry[side] = "data:image/png;base64," + base64.b64encode(blob).decode("ascii")
        entries.append(entry)
    with args.output.open("x", encoding="utf-8") as f:
        f.write(TEMPLATE.replace("__DATA__", json.dumps(entries, ensure_ascii=False)))


if __name__ == "__main__":
    main()
