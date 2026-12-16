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
    return {"targets": info["targets"], "materials": materials, "catalog": info["catalog"]}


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
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:">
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
canvas{width:100%;display:block;touch-action:none;cursor:grab;background:#101519}canvas:active{cursor:grabbing}
.presets{display:flex;flex-wrap:wrap;gap:6px;margin:10px 0}.presets button{padding:5px 10px}
.comparison{margin-top:10px}.comparison input{margin-top:10px}.comparison img{aspect-ratio:auto}
.row{display:flex;align-items:center;gap:12px;justify-content:space-between;margin-bottom:12px}
.row button{flex:none}.field{border-top:1px solid #354048;padding-top:8px;margin-top:10px}#status{font-size:13px}
@media(max-width:720px){body{display:block}aside{height:42dvh}header{padding:10px}main{height:58dvh}h1{font-size:15px}}
</style>
<aside><header><h1>KLETKA · Visual references</h1>
<input id="search" type="search" aria-label="Search" placeholder="Mesh, path, slot, parameter, socket…">
<select id="type" aria-label="Filter"><option value="">All targets</option><option>StaticMesh</option><option>SkeletalMesh</option><option value="view">With wireframe</option><option value="uv">With UV template</option><option value="cards">Game silhouettes</option><option value="bounds">Bounds only</option><option value="dlc">Gastronom DLC</option></select>
<details><summary>Load game silhouettes</summary>
<small>Choose KLETKA/Plugins/GameFeatures/lyra-elevator-core/Resources/ModVisuals/MeshSilhouettes.json from the installed game. Older builds may only support bounds. The file stays local.</small>
<input type="file" id="gallery" aria-label="Game silhouette file" accept=".json">
<small id="feedback" role="status"></small></details>
<div id="status" role="status"></div></header><nav id="list" aria-label="Visual targets"></nav></aside>
<main><article id="details"></article></main>
<script type="application/json" id="catalog">@CATALOG@</script>
<script>
"use strict";
const by=id=>document.getElementById(id);
const {targets,materials,catalog}=JSON.parse(by("catalog").textContent);
by("catalog").remove();
const meshName=id=>id.slice(id.lastIndexOf(".")+1);
const searchable=Object.entries(targets).map(([id,t])=>[id,t,[id,t.skeleton,t.sockets,t.slots,
  ...t.slots.map(([,mat])=>materials[mat])].join(" ").toLowerCase()]);
const put=(parent,tag,text="",style="")=>{
  const e=document.createElement(tag);e.textContent=text;e.className=style;parent.appendChild(e);return e;
};
const details=by("details"), list=by("list");
let current;
// This view uses public dimensions and mesh-relative socket positions only. Bone-relative sockets need a pose.
function projectBounds(t,yaw,pitch){
  const c=Math.cos(yaw),s=Math.sin(yaw),u=Math.cos(pitch),v=Math.sin(pitch);
  const rotate=([x,y,z])=>[x*c-y*s,(x*s+y*c)*v-z*u,(x*s+y*c)*u+z*v];
  const points=Array.from({length:8},(_,mask)=>t.origin.map((o,i)=>o+((mask>>i)&1?1:-1)*t.size[i]/2));
  const sockets=(t.sockets||[]).filter(([,bone])=>!bone).map(([,bone,pos])=>pos);
  const all=[...points,[0,0,0],...sockets].map(rotate);
  const low=[0,1].map(i=>Math.min(...all.map(p=>p[i]))),high=[0,1].map(i=>Math.max(...all.map(p=>p[i])));
  const scale=Math.min(528/Math.max(.001,high[0]-low[0]),272/Math.max(.001,high[1]-low[1]));
  const screen=([x,y])=>[320+(x-(low[0]+high[0])/2)*scale,164+(y-(low[1]+high[1])/2)*scale];
  return {corners:all.slice(0,8).map(screen),pivot:screen(all[8]),sockets:all.slice(9).map(screen),scale,rotate};
}
function boundsDiagram(grid,t){
  const panel=put(grid,"section");put(panel,"h3","Bounds only · pivot in gold");
  const canvas=put(panel,"canvas");canvas.width=640;canvas.height=416;canvas.tabIndex=0;
  canvas.setAttribute("aria-label","Bounding box and pivot. Drag or use arrow keys to rotate.");
  const ctx=canvas.getContext("2d"),presets=put(panel,"div","","presets");
  let yaw=.65,pitch=-.48;
  function drawBox(){
    const {corners,pivot,sockets,scale,rotate}=projectBounds(t,yaw,pitch);
    ctx.clearRect(0,0,640,416);ctx.font="16px system-ui";ctx.textAlign="center";ctx.lineWidth=2;
    const line=([x,y],[a,b],color)=>{ctx.strokeStyle=color;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(a,b);ctx.stroke()};
    const dot=([x,y],r,color)=>{ctx.fillStyle=color;ctx.beginPath();ctx.arc(x,y,r,0,2*Math.PI);ctx.fill()};
    for(let i=0;i<8;i++)for(const bit of [1,2,4])if(!(i&bit))line(corners[i],corners[i|bit],"#86b9c9");
    for(const pos of sockets)dot(pos,4,"#83e3ab");
    dot(pivot,6,"#ffbf61");
    for(const [axis,name,color] of [[[1,0,0],"X","#ff918d"],[[0,1,0],"Y","#83e3ab"],[[0,0,1],"Z","#89bcff"]]){
      const [x,y]=rotate(axis);if(Math.hypot(x,y)<.1)continue;
      line([60,357],[60+x*32,357+y*32],color);
      ctx.fillStyle=color;ctx.fillText(name,60+x*47,362+y*47);
    }
    const step=10**Math.floor(Math.log10(150/scale)),unit=[5,2,1].find(v=>v*step*scale<=150)||1;
    const cm=unit*step,end=603-cm*scale;
    line([end,374],[603,374],"#c4d2d9");for(const x of [end,603])line([x,369],[x,379],"#c4d2d9");
    ctx.fillStyle="#e1edf0";ctx.fillText(Number(cm.toPrecision(3))+" cm",(end+603)/2,360);
  }
  for(const [label,a,b] of [["3D",.65,-.48],["Top · XY",0,-Math.PI/2],["Side · XZ",0,0],["End · YZ",-Math.PI/2,0]]){
    put(presets,"button",label).onclick=()=>{yaw=a;pitch=b;drawBox()};
  }
  const turn=(dx,dy)=>{yaw+=dx;pitch=Math.max(-Math.PI/2,Math.min(Math.PI/2,pitch+dy));drawBox()};
  canvas.onpointerdown=e=>{if(e.isPrimary)canvas.setPointerCapture(e.pointerId)};
  canvas.onpointermove=e=>{if(canvas.hasPointerCapture(e.pointerId))turn(e.movementX*.01,e.movementY*.01)};
  canvas.onkeydown=e=>{
    const move={ArrowRight:[.1,0],ArrowLeft:[-.1,0],ArrowUp:[0,-.1],ArrowDown:[0,.1]}[e.key];
    if(move){e.preventDefault();turn(...move)}
  };
  drawBox();
  put(panel,"small","Drag or use arrow keys to rotate. This box shows scale and pivot only.");
  if((t.sockets||[]).some(([,bone])=>!bone))put(panel,"small","Green dots mark mesh-relative sockets.");
  put(panel,"p","In Unreal, open Tools → Atlas: Mod Inspector and search for the copied ID. Open local mesh preview is available for meshes in your editor project.","hint");
  const comparison=put(panel,"details","","comparison");
  put(comparison,"summary","Compare a screenshot from your installed game");
  put(comparison,"small","Choose a local PNG or JPEG. It stays in this view until you change targets.");
  const input=put(comparison,"input");input.type="file";input.accept="image/png,image/jpeg";
  input.setAttribute("aria-label","Local game screenshot");
  const preview=put(comparison,"div");
  input.onchange=()=>{
    preview.replaceChildren();
    const file=input.files[0];if(!file)return;
    if(!["image/png","image/jpeg"].includes(file.type)){put(preview,"p","Choose a PNG or JPEG.");return}
    const img=put(preview,"img"),url=URL.createObjectURL(file);
    img.alt="Local screenshot for comparison";
    img.onload=()=>URL.revokeObjectURL(url);
    img.onerror=()=>{URL.revokeObjectURL(url);img.remove();put(preview,"p","Unable to read the selected image.")};
    img.src=url;
  };
}
function readMasks(data,catalog,targets){
  if(data?.schema!==1||data.catalog!==catalog||!data.masks||Array.isArray(data.masks))
    throw Error("Choose a silhouette file matching this ModKit version.");
  const keys=Object.keys(targets).filter(key=>!targets[key].view);
  if(keys.length!==Object.keys(data.masks).length)throw Error("Incomplete silhouette file.");
  const masks=new Map();
  for(const key of keys){
    const value=data.masks[key];
    if(typeof value!=="string"||value.length!==1536||!/^[A-Za-z0-9+/]+$/.test(value))
      throw Error("Invalid silhouette for "+key);
    masks.set(key,atob(value));
  }
  return masks;
}
let masks=new Map();
by("gallery").onchange=async e=>{
  const file=e.target.files[0];if(!file)return;
  try{
    if(file.size>16777216)throw Error("Choose MeshSilhouettes.json under 16 MB.");
    const parsed=readMasks(JSON.parse(await file.text()),catalog,targets);
    if(e.target.files[0]!==file)return;
    masks=parsed;
    by("feedback").textContent=masks.size+" local silhouettes loaded.";
    if(by("type").value==="bounds")by("type").value="cards";
    refresh();
  }catch(error){by("feedback").textContent=error.message}
};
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
  if(t.notice&&!masks.has(id))put(details,"p",t.notice,"hint");
  const grid=put(details,"div","","grid");
  if(masks.has(id)){
    const card=put(grid,"section");put(card,"h3","Game silhouette");
    const canvas=put(card,"canvas");canvas.width=canvas.height=96;
    canvas.setAttribute("aria-label","Silhouette of "+meshName(id));
    const ctx=canvas.getContext("2d"),bits=masks.get(id);
    ctx.fillStyle="#ffbf61";
    for(let i=0;i<96*96;i++)if(bits.charCodeAt(i>>3)&(1<<(i&7)))ctx.fillRect(i%96,Math.floor(i/96),1,1);
    put(card,"small","For identification only. Use the bounds for measurements.");
  }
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
    (type==="view"&&t.view)||(type==="cards"&&masks.has(id))||(type==="bounds"&&!t.view&&!masks.has(id))||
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
  if(!filtered.length){details.replaceChildren();put(details,"h2",type==="cards"&&!masks.size?"Load game silhouettes from your installation":"No matching targets");return}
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
