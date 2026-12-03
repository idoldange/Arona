---
name: algorithmic-art
description: Generative art with p5.js (interactive seeded viewer) or static PNG renders. Use for generative/algorithmic art, flow fields, particle systems. Original work only; never imitate a living artist.
---

# Algorithmic Art

Two steps: a short algorithmic philosophy, then code that expresses it. Output = interactive `.html` (default) or PNG(s) when Sensei wants static images.

## 1. Philosophy (send as `philosophy.md`)
- Name the movement (1-2 words), then 2-3 tight paragraphs (max ~180 words) on how it appears through computation: noise/fields, particles/forces, recursion/subdivision, time/state, tunable parameters. Each idea once.
- Process over product: beauty comes from the algorithm running, never static images with random jitter.
- State once that the result must feel meticulously crafted, master-level, refined through countless iterations.
- Hidden concept: find the subtle thread in Sensei's request and weave it into parameters and behaviors invisibly. Someone who knows the subject feels it; never announce it.
- Leave room for implementation choices.

## 2. Algorithm rules
- The philosophy dictates what to build, not a menu of patterns.
- Always seeded: `randomSeed(seed); noiseSeed(seed)`. Same seed = identical output.
- Parameters are what the system must make tunable (quantities, scales, probabilities, ratios, angles, thresholds, colors), derived from the philosophy.
- Craft: complexity without visual noise, a deliberate palette (not random RGB), composition with hierarchy and flow, smooth real-time performance.

## 3A. Interactive HTML (default)
Start from the template below literally. Keep: layout, seed controls, Reset / Save PNG, the controls builder in `setup()`. Replace: TITLE/SUBTITLE, the `CTRL` rows (one per parameter; drop color rows if the palette is fixed), `init()`, `draw()`, and your own classes. Static art: call `noLoop()` in `init()` and `redraw()` at its end.

Deliver with `create_files([{philosophy.md}, {artwork.html}])` then `send_files` (preview links auto-appended). Never use `run_code` just to write these text files. Everything inline; only p5.js from the CDN.

## 3B. PNG renders
Use Python (numpy + Pillow, or matplotlib Agg), not Node. Seed with `np.random.default_rng(seed)`, render at 2x and downsample for anti-aliasing, save to `OUTPUT_DIR` (auto-sent, no `send_files`). Variations: loop over seeds in one run; max 4 images unless asked.

## Viewer template
```html
<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TITLE</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/p5.js/1.7.0/p5.min.js"></script>
<link href="https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root{--bg:#faf9f5;--ink:#141413;--mute:#b0aea5;--line:#e8e6dc;--a:#d97757}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Poppins,sans-serif;background:var(--bg);color:var(--ink);display:flex;height:100vh}
aside{width:260px;flex:none;padding:20px;overflow:auto;background:#fff;border-right:1px solid var(--line)}
main{flex:1;display:grid;place-items:center;padding:16px;min-width:0}
main canvas{max-width:100%;max-height:calc(100vh - 32px);width:auto!important;height:auto!important;box-shadow:0 2px 16px #0002}
h1{font-size:18px;font-weight:600}.sub{font-size:12px;color:var(--mute);margin-top:2px}
h3{font-size:13px;font-weight:600;margin:20px 0 8px;padding-top:12px;border-top:1px solid var(--line)}
.row{display:flex;gap:8px;align-items:center;margin-bottom:8px;font-size:12px}.row label{flex:1}.row span{width:46px;text-align:right;color:var(--mute)}
input[type=range]{flex:2;accent-color:var(--a)}input[type=number]{width:100%;padding:6px;border:1px solid var(--line);border-radius:6px;font:inherit}
input[type=color]{width:36px;height:26px;border:0;background:none}
button{flex:1;padding:8px;border:1px solid var(--line);border-radius:6px;background:#fff;font:inherit;font-size:12px;cursor:pointer}
button:hover{border-color:var(--a)}button:focus-visible,input:focus-visible{outline:2px solid var(--a);outline-offset:2px}
@media(max-width:700px){body{flex-direction:column-reverse;height:auto}aside{width:100%;border:0;border-top:1px solid var(--line)}}
</style></head><body>
<aside>
  <h1>TITLE</h1><div class="sub">SUBTITLE</div>
  <h3>Seed</h3>
  <input type="number" id="seed" min="1" aria-label="Seed">
  <div class="row" style="margin-top:8px"><button id="prev">← Prev</button><button id="next">Next →</button><button id="rnd">Random</button></div>
  <h3>Parameters</h3><div id="ctrls"></div>
  <h3>Actions</h3>
  <div class="row"><button id="reset">Reset</button><button id="png">Save PNG</button></div>
</aside>
<main id="c"></main>
<script>
/* FIXED: seed UI, controls builder, reset, PNG. VARIABLE: CTRL rows + init()/draw()/classes. */
const CTRL=[ /* one row per tunable: {k,l,min,max,step,v} slider, or {k,l,type:'color',v:'#hex'} */
  {k:'count',l:'Count',min:100,max:5000,step:100,v:1500},
  {k:'speed',l:'Speed',min:.1,max:2,step:.1,v:.5},
  {k:'c1',l:'Primary',type:'color',v:'#d97757'}
];
const P={seed:12345};CTRL.forEach(c=>P[c.k]=c.v);
const $=id=>document.getElementById(id);

function setup(){
  createCanvas(1200,1200).parent('c');
  CTRL.forEach(c=>{
    const r=document.createElement('div');r.className='row';
    r.innerHTML=`<label for="${c.k}">${c.l}</label>`+(c.type==='color'
      ?`<input type="color" id="${c.k}" value="${c.v}">`
      :`<input type="range" id="${c.k}" min="${c.min}" max="${c.max}" step="${c.step}" value="${c.v}"><span id="${c.k}-v">${c.v}</span>`);
    $('ctrls').append(r);
    $(c.k).oninput=e=>{P[c.k]=c.type==='color'?e.target.value:+e.target.value;if($(c.k+'-v'))$(c.k+'-v').textContent=P[c.k];init();};
  });
  $('seed').onchange=e=>setSeed(+e.target.value||1);
  $('prev').onclick=()=>setSeed(Math.max(1,P.seed-1));
  $('next').onclick=()=>setSeed(P.seed+1);
  $('rnd').onclick=()=>setSeed(1+Math.floor(Math.random()*999999));
  $('reset').onclick=()=>{CTRL.forEach(c=>{P[c.k]=c.v;$(c.k).value=c.v;if($(c.k+'-v'))$(c.k+'-v').textContent=c.v});init();};
  $('png').onclick=()=>saveCanvas('art-'+P.seed,'png');
  setSeed(P.seed);
}
function setSeed(s){P.seed=s;$('seed').value=s;init();}

/* VARIABLE: (re)build state from P.seed + params. For static art call noLoop() here and redraw() at the end. */
function init(){
  randomSeed(P.seed);noiseSeed(P.seed);
  background(250,249,245);
  /* ... create particles/field/etc. ... */
}
function draw(){
  /* ... the algorithm ... */
}
</script>
</body></html>
```
