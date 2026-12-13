# Copyright Callback LLP. All Rights Reserved.
"""Run from Unreal's Tools > Execute Python Script, or with Python 3 and no extra packages."""
import hashlib
import json
from pathlib import Path
import sys
import webbrowser
import zlib


def read_catalog(catalog, references):
    rows = catalog.read_text(encoding="utf-8-sig")
    info = json.loads(zlib.decompress(references.read_bytes()))
    if info.get("schema") != 1 or info.get("catalog") != hashlib.sha256(rows.encode("utf-8")).hexdigest():
        raise ValueError("Mismatched visual catalog and previews. Update both files from the same SDK release.")
    targets, materials, kinds, slots = set(), {}, {}, {}
    for line in rows.splitlines():
        fields = line.split("\t")
        row, key = fields[:2]
        if row == "Mesh":
            targets.add(key)
        elif row == "TargetKind":
            kinds[key] = fields[2]
        elif row == "Slot":
            slots.setdefault(key, []).append(fields[2:])
        elif row == "TextureParameter":
            materials.setdefault(key, []).append(fields[2:])
    if targets != set(info["targets"]) or targets != set(kinds):
        raise ValueError("Incomplete visual references. Restore this SDK from its original archive.")
    for key, entry in info["targets"].items():
        entry.update(kind=kinds[key], slots=slots.get(key, []))
    return {"targets": info["targets"], "materials": materials}


def build(root):
    data = read_catalog(root / "Config/MeshVisualTargets.txt", root / "References/MeshVisualPreviews.bin")
    out = root / "Saved/AtlasAuthoring/VisualReference/index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    # All catalog strings become text nodes. The offline page has no external dependencies.
    payload = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    out.write_text(PAGE.replace("@CATALOG@", payload), encoding="utf-8")
    return out


PAGE = r"""<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:">
<title>Visual references • KLETKA ModKit</title>
<style>
*{box-sizing:border-box}
body{margin:0;color:#e5e9ec;background:#13171a;font:15px/1.5 system-ui,sans-serif;display:grid;grid-template-columns:clamp(280px,29vw,420px) 1fr;height:100dvh;color-scheme:dark}
aside,main{min-width:0;min-height:0}aside{background:#1b2125;display:flex;flex-direction:column;border-right:1px solid #364047}
header{padding:18px}h1,h2,h3,p{margin:0 0 10px}h1{font-size:19px}h2{font-size:26px;line-height:1.2}
h3{font-size:14px;letter-spacing:1px;text-transform:uppercase;color:#b1bfca;margin:20px 0 9px}
small,.hint{color:#acbdc9}small{display:block;font-size:12px}
button,input,select{font:inherit;color:inherit;background:#101519;border:1px solid #46515b;border-radius:6px;padding:8px 11px}
input,select{width:100%;margin-bottom:8px}button,a{cursor:pointer}button:hover,button:focus,a:hover{color:#ffcb83;border-color:#ffcb83}
#list,main{overflow:auto;scrollbar-color:#50616c #151a1e}#list{border-top:1px solid #364047;flex:1}
#list button{display:block;width:100%;text-align:left;background:none;border:0;border-bottom:1px solid #333a40;border-radius:0;padding:10px 18px;overflow-wrap:anywhere}
#list button[aria-current=true]{background:#423629;box-shadow:inset 4px 0 #ffbf61;color:#ffcb83}
main{padding:clamp(16px,3vw,44px);overflow-wrap:anywhere}article{max-width:1100px;margin:auto}
a,.eyebrow{color:#ffbf61}a{display:inline-block;margin-top:8px}.eyebrow{letter-spacing:1.5px;text-transform:uppercase;font-size:12px;margin-bottom:8px}
code{font:13px/1.45 ui-monospace,monospace;color:#c1d9e7;user-select:all;display:block;overflow-wrap:anywhere}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:12px}
section{padding:16px;border:1px solid #344047;background:#1a2024;border-radius:8px;margin-bottom:10px;min-width:0}
section h3{margin-top:0}img{background:#101519;max-height:360px;display:block;object-fit:contain;aspect-ratio:1;width:100%}
.row{display:flex;align-items:center;gap:12px;justify-content:space-between;margin-bottom:12px}
.row button{flex:none}.field{border-top:1px solid #354048;padding-top:8px;margin-top:10px}#status{font-size:13px}
@media(max-width:720px){body{display:block}aside{height:42dvh}header{padding:10px}main{height:58dvh}h1{font-size:15px}}
</style>
<aside><header><h1>KLETKA · Visual references</h1>
<input id="search" type="search" aria-label="Search" placeholder="Mesh, path, slot, parameter, socket…">
<select id="type" aria-label="Filter"><option value="">All targets</option><option>StaticMesh</option><option>SkeletalMesh</option><option value="view">With wireframe</option><option value="uv">With UV template</option><option value="bounds">Bounds only</option><option value="dlc">Gastronom DLC</option></select>
<div id="status" role="status"></div></header><nav id="list" aria-label="Visual targets"></nav></aside>
<main><article id="details"></article></main>
<script type="application/json" id="catalog">@CATALOG@</script>
<script>
"use strict";
const by=id=>document.getElementById(id);
const {targets,materials}=JSON.parse(by("catalog").textContent);
by("catalog").remove();
const meshName=id=>id.slice(id.lastIndexOf(".")+1);
const searchable=Object.entries(targets).map(([id,t])=>[id,t,[id,t.skeleton,t.sockets,t.slots,
  ...t.slots.map(([,mat])=>materials[mat])].join(" ").toLowerCase()]);
const put=(parent,tag,text="",style="")=>{
  const e=document.createElement(tag);e.textContent=text;e.className=style;parent.appendChild(e);return e;
};
const details=by("details"), list=by("list");
let current;
function boundsDiagram(grid,t){
  const panel=put(grid,"section");put(panel,"h3","Bounds only · pivot in gold");
  const canvas=put(panel,"canvas");canvas.width=640;canvas.height=320;canvas.style.width="100%";
  canvas.setAttribute("aria-label","Top and side views of the bounding box relative to the pivot");
  const ctx=canvas.getContext("2d");ctx.font="16px system-ui";ctx.textAlign="center";
  const low=t.origin.map((v,i)=>v-t.size[i]/2),high=t.origin.map((v,i)=>v+t.size[i]/2);
  const min=low.map(v=>Math.min(0,v)),max=high.map(v=>Math.max(0,v));
  const scale=232/Math.max(0.01,...max.map((v,i)=>v-min[i]));
  for(const [x,axis,title] of [[160,1,"Top · X / Y"],[480,2,"Side · X / Z"]]){
    const px=x-(min[0]+max[0])*scale/2,py=145+(min[axis]+max[axis])*scale/2;
    ctx.fillStyle="#101519";ctx.fillRect(x-154,0,308,282);
    ctx.strokeStyle="#86b9c9";ctx.lineWidth=2;
    ctx.strokeRect(px+low[0]*scale,py-high[axis]*scale,Math.max(1,t.size[0]*scale),Math.max(1,t.size[axis]*scale));
    ctx.fillStyle="#ffbf61";ctx.beginPath();ctx.arc(px,py,5,0,2*Math.PI);ctx.fill();
    ctx.fillStyle="#e1edf0";ctx.fillText(title,x,308);
  }
  put(panel,"small","Scaled from dimensions. Check the actual shape and surface in game.");
}
function draw(id){
  const t=targets[id]; if(!t)return;
  current=id;details.replaceChildren();details.parentElement.scrollTop=0;
  const prev=list.querySelector('[aria-current=true]');if(prev)prev.removeAttribute("aria-current");
  const button=document.getElementById("row"+id);if(button)button.setAttribute("aria-current","true");
  put(details,"div",id.split("/")[1]+"  /  "+t.kind,"eyebrow");
  put(details,"h2",meshName(id));
  const row=put(details,"div","","row"),code=put(row,"code",id);
  const copy=put(row,"button","Copy ID");
  copy.onclick=async()=>{try{await navigator.clipboard.writeText(id);copy.textContent="Copied"}
    catch{const range=document.createRange();range.selectNodeContents(code);getSelection().removeAllRanges();getSelection().addRange(range);copy.textContent="Press Ctrl+C"}};
  if(id.startsWith("/GastronomCore/"))put(details,"p","Gastronom target. Test with the DLC active. This ID does not include the DLC asset.","hint");
  const box=put(details,"section");
  put(box,"strong","Bounds (X × Y × Z)    "+t.size.join(" × ")+" cm");
  put(box,"div","Center relative to pivot    "+t.origin.join(", ")+" cm","hint");
  if(t.skeleton){put(box,"div","Skeleton","field");put(box,"code",t.skeleton)}
  if(t.notice)put(details,"p",t.notice,"hint");
  const grid=put(details,"div","","grid");
  if(!t.view)boundsDiagram(grid,t);
  for(const [key,label] of [["view","Wireframe"],["uv","UV 0 · 1024 px"]]){
    if(!t[key])continue;
    const panel=put(grid,"section");put(panel,"h3",label);
    const img=put(panel,"img");img.alt=label+" for "+meshName(id);img.src="data:image/png;base64,"+t[key];
    if(key==="uv"){
      const a=put(panel,"a","Download transparent PNG");a.href=img.src;a.download=meshName(id)+"_UV0.png";
      const [x,y,w]=t.window;
      put(panel,"small","UV channels: "+t.channels+" · Square origin ("+x+", "+y+"), width "+w+" UV units.");
      if(x!==0||y!==0||w!==1)put(panel,"small","UVs extend outside 0–1. Use the indicated origin and scale.");
    }
  }
  put(details,"h3","Material slots · "+t.slots.length);
  for(const [name,mat] of t.slots){
    const panel=put(details,"section");put(panel,"strong",name||"Unnamed slot");put(panel,"code",mat||"No material assigned");
    const params=materials[mat]||[];
    if(!params.length)put(panel,"small","No texture parameters listed.");
    for(const [key,path] of params){
      const f=put(panel,"div",key,"field");put(f,"code",path||"No texture assigned");
    }
  }
  const sockets=t.sockets||[];
  put(details,"h3","Sockets · "+sockets.length);
  for(const [name,bone,pos,rot] of sockets){
    const panel=put(details,"section");put(panel,"strong",name);
    put(panel,"div",bone?"Parent bone    "+bone:"Relative to mesh");
    put(panel,"div","XYZ    "+pos.join(", ")+" cm   ·   Pitch, yaw, roll    "+rot.join(", ")+"°","hint");
  }
  put(details,"p","Use the ID for a visual patch. Verify materials and animation in the installed game.","hint");
}
function refresh(){
  const q=by("search").value.trim().toLowerCase(), type=by("type").value;
  const filtered=searchable.filter(([id,t,index])=>(!type||t.kind===type||(type==="uv"&&t.uv)||
    (type==="view"&&t.view)||(type==="bounds"&&!t.view)||
    (type==="dlc"&&id.startsWith("/GastronomCore/")))&&(!q||index.includes(q)));
  by("status").textContent=filtered.length+" / "+searchable.length+" targets";
  list.replaceChildren();list.scrollTop=0;
  const fragment=document.createDocumentFragment();
  for(const [id,t] of filtered){
    const item=put(fragment,"button",meshName(id));item.id="row"+id;item.title=id;
    put(item,"small",id.split("/")[1]+" · "+t.kind+(t.uv?" · UV":""));
    item.onclick=()=>{draw(id);history.replaceState(null,"","#"+encodeURIComponent(id))};
  }
  list.append(fragment);
  if(!filtered.length){details.replaceChildren();put(details,"h2","No matching targets");return}
  const choice=filtered.find(([id])=>id===current)||filtered[0];
  draw(choice[0]);by("row"+choice[0]).scrollIntoView({block:"center"});
}
try{current=decodeURIComponent(location.hash.slice(1))}catch{}
if(!Object.hasOwn(targets,current))current=searchable.find(([id])=>id.endsWith(".Paper_00"))?.[0];
let debounce;
by("search").oninput=()=>{clearTimeout(debounce);debounce=setTimeout(refresh,100)};
by("type").onchange=refresh;
refresh();
</script></html>"""


if __name__ == "__main__":
    page = build(Path(__file__).resolve().parents[1])
    print("Visual references", page)
    if "--build-only" not in sys.argv and not webbrowser.open(page.as_uri()):
        print("Open this local page in a browser", page)
