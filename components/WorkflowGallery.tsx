"use client";
import { useEffect, useRef } from "react";
import { AudioLines, Camera, Check, ClipboardList, FileCheck2, ScanLine } from "lucide-react";

const stages = [
  {icon:ClipboardList,title:"Choose your profession",caption:"Your workspace"},
  {icon:AudioLines,title:"Describe what you see",caption:"Voice note"},
  {icon:Camera,title:"Capture evidence",caption:"Add a photo"},
  {icon:FileCheck2,title:"Send for review",caption:"Check your report"}
];
export function WorkflowGallery(){
 const evidence = useRef<HTMLDivElement>(null);
 const board = useRef<HTMLDivElement>(null);
 useEffect(() => {
   const element = board.current;
   if (!element) return;
   const cards = Array.from(element.querySelectorAll("li"));
   const path = element.querySelector("path");
   const reduce = matchMedia("(prefers-reduced-motion: reduce)");
   let frame = 0;
   // Measure both sections before changing styles. Only write a changed animation phase.
   let lastStack = -1, lastBoard = -1;
   const arrivals = new WeakMap<Element, number>();
   function update() {
     frame = 0;
     if (!element || !path) return;
     const rect = element.getBoundingClientRect();
     const stack = evidence.current;
     if (stack) {
       const bounds = stack.getBoundingClientRect();
       const travel = bounds.height + innerHeight * .18;
       const progress = reduce.matches ? 1 : Math.min(1, Math.max(0, (innerHeight * .92 - bounds.top) / travel));
       if (progress !== lastStack) Array.from(stack.children).forEach((card, index) => {
         const phase = Math.min(1, Math.max(0, progress * 3 - index));
         if (arrivals.get(card) === phase) return;
         arrivals.set(card, phase);
         (card as HTMLElement).style.setProperty("--arrival", String(phase));
       });
       lastStack = progress;
     }
     const progress = reduce.matches ? 1 : Math.max(0, Math.min(1,
       (innerHeight * .9 - rect.top) / (rect.height + innerHeight * .24)));
     if (progress === lastBoard) return;
     lastBoard = progress;
     const phase = progress * (cards.length - .45);
     cards.forEach((card, index) => {
       const reveal = progress === 1 ? 1 : Math.max(0, Math.min(1, (phase - index) / .55));
       if (arrivals.get(card) === reveal) return;
       arrivals.set(card, reveal);
       card.style.opacity = String(reveal);
       card.style.transform = reveal === 1 ? 'none' : 'translateY(' + (1-reveal)*42 + 'px)';
     });
     path.style.strokeDashoffset = String(1 - Math.min(1, phase / (cards.length-1)));
   }
   function schedule(){ if (!frame) frame=requestAnimationFrame(update); }
   function layout(){
     if (!element || !path) return;
     const svg=path.ownerSVGElement!;
     const viewBox = "0 0 "+element.clientWidth+" "+element.clientHeight;
     const points=cards.map(card=>[card.offsetLeft+card.offsetWidth/2,card.offsetTop+card.querySelector(".mini-sheet")!.clientHeight/2]);
     svg.setAttribute("viewBox", viewBox);
     path.setAttribute("d",points.map(([x,y],i)=>(i?"L":"M")+x+" "+y).join(" "));
     schedule();
   }
   const observer=new ResizeObserver(layout);
   observer.observe(element);
   if (evidence.current) observer.observe(evidence.current);
   cards.forEach(card=>observer.observe(card));
   layout();
   window.addEventListener("scroll",schedule,{passive:true});
   window.addEventListener("resize",layout);
   reduce.addEventListener("change",schedule);
   return ()=>{observer.disconnect();cancelAnimationFrame(frame);window.removeEventListener("scroll",schedule);window.removeEventListener("resize",layout);reduce.removeEventListener("change",schedule);};
 },[]);
 return <>
 <section id="workflow" className="product-section"><small className="section-label">How it works</small><h2>From conversation to report.</h2>
 <div className="journey" ref={board}><svg className="journey-line" viewBox="0 0 1000 400" preserveAspectRatio="none" aria-hidden="true"><path pathLength="1" d="M-30 345 H90 Q115 345 140 315 L320 112 Q338 92 360 106 L576 238 Q604 256 625 231 L806 56 Q827 35 855 35 H1040"/></svg>
 <ol>{stages.map(({icon:Icon,title,caption},i)=><li key={title}><div className="mini-sheet"><Icon size={30}/><div className={"sheet-art art-"+i} aria-hidden="true">{i===0?<><Check/><i/><Check/><i/></>:i===1?Array.from({length:18},(_,j)=><i key={j} style={{height:Math.round(8+Math.abs(Math.sin(j*2)*30))}}/>):i===2?<ScanLine/>:<><FileCheck2/><i/></>}</div><small>{caption}</small></div><h3>{title}</h3></li>)}</ol></div></section>
 <section id="features" className="feature-band"><div className="product-section"><small className="section-label">Example · Equipment inspection</small><h2>One reading. Its evidence.</h2><div className="evidence-board"><div className="capture-photo" role="img" aria-label="Close-up of electronics fieldwork"><span><Camera size={15}/> Field capture</span></div><div className="reading-stack" ref={evidence}><div className="signal-note"><AudioLines/> Spoken observation</div><div className="reading-slip"><small>Motor temperature</small><strong>78 <em>°C</em></strong><span><Check size={16}/> Linked to field note</span></div><div className="review-slip"><FileCheck2/> Ready for expert review</div></div></div></div></section></>;
}
