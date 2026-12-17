"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

const residues: ReadonlyArray<readonly [number, number, string, number]> = [[169.2,152.1,"THR",1],[178.6,127.7,"THR",2],[161.3,105.7,"CYS",3],[171.4,80.0,"CYS",4],[158.5,59.6,"PRO",5],[167.6,36.9,"SER",6],[182.6,30.6,"ILE",7],[206.2,23.5,"VAL",8],[204.9,49.6,"ALA",9],[203.7,63.1,"ARG",10],[226.0,47.4,"SER",11],[241.6,54.3,"ASN",12],[234.0,82.0,"PHE",13],[243.4,82.8,"ASN",14],[269.1,71.7,"VAL",15],[270.6,90.8,"CYS",16],[267.0,112.0,"ARG",17],[288.4,103.4,"LEU",18],[309.2,118.4,"PRO",19],[292.1,141.8,"GLY",20],[283.0,137.5,"THR",21],[261.3,155.8,"PRO",22],[234.9,144.7,"GLU",23],[229.7,149.9,"ALA",24],[251.4,132.6,"ILE",25],[243.9,112.0,"CYS",26],[216.7,113.9,"ALA",27],[224.1,107.5,"THR",28],[242.7,87.7,"TYR",29],[222.4,73.3,"THR",30],[196.4,79.4,"GLY",31],[189.1,94.6,"CYS",32],[176.9,120.7,"ILE",33],[177.9,146.5,"ILE",34],[152.8,160.6,"ILE",35],[147.9,186.5,"PRO",36],[127.2,177.1,"GLY",37],[128.0,157.3,"ALA",38],[109.1,137.5,"THR",39],[120.1,116.9,"CYS",40],[102.3,104.0,"PRO",41],[94.8,76.3,"GLY",42],[112.6,67.3,"ASP",43],[135.4,79.7,"TYR",44],[128.5,69.9,"ALA",45],[155.0,63.5,"ASN",46]];

/** Reference drawing from the 46 C-alpha coordinates in tests/fixtures/1CRN.pdb,
 * chain A. Orthographic principal-axis projection, smoothed and ordered by depth.
 * Hues indicate depth solely for legibility. No project data or WebGL is loaded.
 */
export default function StructurePlate() {
  const [mode, setMode] = useState<"trace" | "nodes">("trace");
  const [index, setIndex] = useState(0);
  const [x, y, name, number] = residues[index];
  const nodes = mode === "nodes";
  return <figure className="atlas-plate" aria-label="参考图：1CRN，A 链的 Cα 主链二维投影">
    <div className="plate-head"><div className="plate-label"><span className="plate-marker" />参考图谱 <span>Reference plate</span></div>
      <div className="plate-modes" role="group" aria-label="参考图显示">
        <button type="button" aria-pressed={!nodes} onClick={() => setMode("trace")}>主链轨迹</button>
        <button type="button" aria-pressed={nodes} onClick={() => setMode("nodes")}>残基定位</button>
      </div>
    </div>
    <svg className="plate-drawing" viewBox="0 0 400 215" fill="none" aria-hidden="true" focusable="false">
      <g stroke="#809abc" strokeWidth=".65" opacity=".36">
        <path d="M35 106h329 M202 13v185" strokeDasharray="2 6" />
        <ellipse cx="202" cy="106" rx="131" ry="77" strokeDasharray="2 7" />
        <path d="M20 31V19h12 M380 31V19h-12 M20 179v12h12 M380 179v12h-12" />
      </g>
      <g stroke="#bdd3ee" strokeWidth="1" opacity=".45">
        {Array.from({ length: 25 }, (_, i) => <path key={i} d={`M${56+i*12} 203v-${i%4===0?6:3}`} />)}
      </g>
      <g className="plate-trace" opacity={nodes ? .45 : 1} strokeWidth="7.2" strokeLinecap="round">
      <path d="M288.4,103.4 C295.4,104.4 308.6,112.0 309.2,118.4" stroke="#526fa6" />
      <path d="M128.0,157.3 C125.0,150.7 110.4,144.3 109.1,137.5" stroke="#526fa6" />
      <path d="M267.0,112.0 C269.9,114.1 281.4,102.3 288.4,103.4" stroke="#526fa6" />
      <path d="M243.4,82.8 C249.2,81.1 264.6,70.4 269.1,71.7" stroke="#526fa6" />
      <path d="M127.2,177.1 C123.9,172.2 131.1,163.9 128.0,157.3" stroke="#526fa6" />
      <path d="M309.2,118.4 C309.8,124.8 296.4,138.6 292.1,141.8" stroke="#526fa6" />
      <path d="M203.7,63.1 C207.2,62.7 219.7,48.9 226.0,47.4" stroke="#526fa6" />
      <path d="M109.1,137.5 C107.7,130.8 121.2,122.5 120.1,116.9" stroke="#526fa6" />
      <path d="M234.0,82.0 C234.3,86.7 237.5,84.5 243.4,82.8" stroke="#526fa6" />
      <path d="M128.5,69.9 C131.8,67.2 150.6,64.5 155.0,63.5" stroke="#526fa6" />
      <path d="M169.2,152.1 C170.8,148.0 179.9,135.4 178.6,127.7" stroke="#526fa6" />
      <path d="M226.0,47.4 C232.4,46.0 240.3,48.5 241.6,54.3" stroke="#6889bf" />
      <path d="M269.1,71.7 C273.6,73.1 271.0,84.1 270.6,90.8" stroke="#6889bf" />
      <path d="M270.6,90.8 C270.2,97.5 264.0,110.0 267.0,112.0" stroke="#6889bf" />
      <path d="M182.6,30.6 C189.1,28.4 202.5,20.3 206.2,23.5" stroke="#6889bf" />
      <path d="M292.1,141.8 C287.7,144.9 288.1,135.1 283.0,137.5" stroke="#6889bf" />
      <path d="M178.6,127.7 C177.2,120.0 162.5,113.6 161.3,105.7" stroke="#6889bf" />
      <path d="M147.9,186.5 C143.6,189.2 130.5,181.9 127.2,177.1" stroke="#6889bf" />
      <path d="M167.6,36.9 C171.6,32.1 176.2,32.8 182.6,30.6" stroke="#6889bf" />
      <path d="M241.6,54.3 C242.9,60.0 233.7,77.2 234.0,82.0" stroke="#6889bf" />
      <path d="M204.9,49.6 C204.5,56.2 200.2,63.4 203.7,63.1" stroke="#6889bf" />
      <path d="M120.1,116.9 C119.0,111.4 106.5,110.8 102.3,104.0" stroke="#6889bf" />
      <path d="M135.4,79.7 C138.1,80.2 125.2,72.6 128.5,69.9" stroke="#6889bf" />
      <path d="M161.3,105.7 C160.1,97.7 171.8,87.7 171.4,80.0" stroke="#6889bf" />
      <path d="M206.2,23.5 C209.9,26.7 205.3,43.0 204.9,49.6" stroke="#6889bf" />
      <path d="M102.3,104.0 C98.1,97.2 93.1,82.4 94.8,76.3" stroke="#8ca9da" />
      <path d="M283.0,137.5 C277.9,139.8 269.3,154.6 261.3,155.8" stroke="#8ca9da" />
      <path d="M152.8,160.6 C147.8,167.3 152.2,183.8 147.9,186.5" stroke="#8ca9da" />
      <path d="M261.3,155.8 C253.3,157.0 240.2,145.7 234.9,144.7" stroke="#8ca9da" />
      <path d="M171.4,80.0 C170.9,72.4 159.2,66.8 158.5,59.6" stroke="#8ca9da" />
      <path d="M158.5,59.6 C157.9,52.5 163.6,41.8 167.6,36.9" stroke="#8ca9da" />
      <path d="M177.9,146.5 C173.8,153.1 157.8,154.0 152.8,160.6" stroke="#8ca9da" />
      <path d="M94.8,76.3 C96.5,70.2 105.8,66.7 112.6,67.3" stroke="#8ca9da" />
      <path d="M112.6,67.3 C119.3,67.8 132.8,79.3 135.4,79.7" stroke="#8ca9da" />
      <path d="M234.9,144.7 C229.6,143.7 226.9,152.0 229.7,149.9" stroke="#8ca9da" />
      <path d="M176.9,120.7 C175.0,129.3 181.9,139.8 177.9,146.5" stroke="#adcbf3" />
      <path d="M189.1,94.6 C185.8,101.4 178.8,112.0 176.9,120.7" stroke="#adcbf3" />
      <path d="M243.9,112.0 C238.1,108.9 220.0,114.7 216.7,113.9" stroke="#adcbf3" />
      <path d="M251.4,132.6 C253.7,126.2 249.7,115.2 243.9,112.0" stroke="#adcbf3" />
      <path d="M196.4,79.4 C190.8,83.0 192.3,87.7 189.1,94.6" stroke="#adcbf3" />
      <path d="M229.7,149.9 C232.4,147.9 249.0,138.9 251.4,132.6" stroke="#adcbf3" />
      <path d="M222.4,73.3 C214.7,71.9 201.9,75.9 196.4,79.4" stroke="#d4e6ff" />
      <path d="M242.7,87.7 C242.5,82.0 230.1,74.7 222.4,73.3" stroke="#d4e6ff" />
      <path d="M216.7,113.9 C213.4,113.1 219.8,111.8 224.1,107.5" stroke="#d4e6ff" />
      <path d="M224.1,107.5 C228.5,103.1 243.0,93.4 242.7,87.7" stroke="#d4e6ff" />
      </g>
      {nodes && <g className="plate-nodes">
        {residues.map(([px, py, , seq]) => <circle key={seq} cx={px} cy={py} r="2.7" fill="#d9edff" />)}
        <path d={`M20 ${y}H380 M${x} 19V191`} stroke="#efc391" opacity=".65" strokeWidth=".8" strokeDasharray="3 4" />
        <circle data-testid="atlas-selected-node" data-residue={number} cx={x} cy={y} r="8.2" stroke="#ffca93" strokeWidth="1.8" />
        <circle cx={x} cy={y} r="3.6" fill="#ffbe74" />
        <path className="plate-sweep" d="M34 13v183" stroke="#b5e7ff" strokeWidth="1.4" />
      </g>}
      {!nodes && <g stroke="#f3b77a" strokeWidth="1.25">
        <path d="M169.2,152.1l-20,21H52 M155.0,63.5l-15,-20H70" />
        <circle cx="169.2" cy="152.1" r="3.7" fill="#ffbf79" />
        <circle cx="155.0" cy="63.5" r="3.7" fill="#ffbf79" />
      </g>}
      {!nodes && <g fill="#f3c99d" fontSize="10" fontFamily="Consolas, monospace">
        <text x="51" y="168.1">N</text><text x="69" y="38.5">C</text>
      </g>}
    </svg>
    {nodes && <div className="plate-inspector">
      <output aria-live="polite">A : {name} {number}</output>
      <button type="button" aria-label="上一个参考残基" disabled={!index} onClick={() => setIndex(index - 1)}><ChevronLeft size={15} aria-hidden="true" /></button>
      <input type="range" aria-label="参考图残基" min="1" max={residues.length} value={index + 1} aria-valuetext={`${name} ${number}`} onChange={e => setIndex(Number(e.target.value) - 1)} />
      <button type="button" aria-label="下一个参考残基" disabled={index === residues.length - 1} onClick={() => setIndex(index + 1)}><ChevronRight size={15} aria-hidden="true" /></button>
    </div>}
    <figcaption><span>1CRN <i>/</i> Crambin</span><span>A 链 · Cα 投影</span></figcaption>
  </figure>;
}
