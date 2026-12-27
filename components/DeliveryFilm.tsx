"use client";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import {
  Pause,
  Play,
  RotateCcw,
  Camera,
  Mic,
  FileCheck2,
  MessageSquareText,
  ScanLine,
} from "lucide-react";
import "./delivery-film.css";

const chapters = [
  {
    label: "Capture",
    icon: Camera,
    title: "What’s on the slip?",
    copy: "Mira asks for a photo. The worker attaches the slip and enters 12.",
  },
  {
    label: "Count",
    icon: Mic,
    title: "“I counted ten.”",
    copy: "Kaarya links the worker’s spoken count to the photo of the slip.",
  },
  {
    label: "Compare",
    icon: ScanLine,
    title: "Two items short.",
    copy: "Kaarya flags the mismatch. The worker checks the report and submits it.",
  },
  {
    label: "Review",
    icon: MessageSquareText,
    title: "One quick recount.",
    copy: "The reviewer requests a recount. The worker confirms ten and resubmits.",
  },
  {
    label: "Approve",
    icon: FileCheck2,
    title: "Report approved.",
    copy: "The reviewer approves the report. Both missing items stay on record.",
  },
];
const seconds = 5;
const duration = seconds * chapters.length;
const stamp = (s: number) => "0:" + String(Math.floor(s)).padStart(2, "0");

function Shipment({ count }: { count: boolean }) {
  return (
    <svg viewBox="0 0 560 400" className="film-art" aria-hidden="true">
      <defs>
        <g id="ka-carton">
          <path fill="#d79512" d="M0 0 46 23V72L0 49Z" />
          <path fill="#ffce20" d="M46 23 92 0V49L46 72Z" />
          <path fill="#fff16a" d="M0 0 46-23 92 0 46 23Z" />
          <path fill="#fffac3" d="M18-9 29-14.5 75 8.5 64 14Z" />
          <path fill="#f0e0a4" d="M64 14 75 8.5V24L64 29Z" />
          <path fill="#fff" d="M6 15 30 27V43L6 31Z" />
          <path
            stroke="#393328"
            strokeWidth="7"
            strokeDasharray="1 2 3 1 2 3"
            d="M10 23 26 31"
          />
          <path stroke="#785319" strokeWidth="2" d="M33 51l8 4m-8 0 8 4" />
        </g>
      </defs>
      <g className={count ? "film-lot" : "film-lot film-distant"}>
        <path fill="#0c0d15" d="M24 168 280 40 536 168V197L280 325 24 197Z" />
        <path
          fill="#505160"
          stroke="#868795"
          d="M24 168 280 40 536 168 280 296Z"
        />
        <path fill="#353642" d="M24 169 280 297V316L24 188Z" />
        <path
          stroke="#626371"
          strokeWidth="3"
          d="M45 188 260 295M301 295 516 188"
        />
        {Array.from({ length: 12 }, (_, i) => {
          const a = i % 4,
            b = Math.floor(i / 4),
            x = 184 + (a - b) * 50,
            y = 58 + (a + b) * 25;
          return (
            <g key={i} transform={`translate(${x} ${y})`}>
              {i === 7 || i === 11 ? (
                <path
                  className="film-empty"
                  d="M0 49 46 26 92 49 46 72Z"
                  fill="#ff935023"
                  stroke="#ffbc86"
                  strokeWidth="2"
                  strokeDasharray="5 4"
                />
              ) : (
                <g
                  className="film-box"
                  style={{ animationDelay: i * 90 + "ms" }}
                >
                  <use href="#ka-carton" />
                </g>
              )}
            </g>
          );
        })}
      </g>
      {count ? (
        <g className="film-voice">
          <rect x="112" y="308" width="336" height="66" rx="33" fill="#fff" />
          <g stroke="#1c1d26" strokeWidth="4" strokeLinecap="round">
            {[9, 21, 32, 14, 24, 9].map((n, i) => (
              <path
                className="film-bar"
                key={i}
                style={{ animationDelay: i * 80 + "ms" }}
                d={`M${140 + i * 7} ${341 - n / 2}v${n}`}
              />
            ))}
          </g>
          <text x="199" y="349" fontSize="23" fontWeight="700" fill="#23232d">
            10 items received
          </text>
        </g>
      ) : (
        <g transform="translate(156 38) rotate(-7 124 158)">
          <g className="film-paper">
            <rect
              x="7"
              y="10"
              width="248"
              height="312"
              rx="12"
              fill="#080811"
              opacity=".36"
            />
            <rect width="248" height="312" rx="12" fill="#fff" />
            <rect x="22" y="25" width="33" height="8" fill="#ffe600" />
            <g fill="#262630">
              <text x="22" y="70" fontSize="28" fontWeight="750">
                Delivery slip
              </text>
              <text x="22" y="99" fontSize="16" letterSpacing="2">
                KA-1042
              </text>
              <path
                stroke="#c7c7d0"
                strokeDasharray="5 4"
                d="M20 120H228 M20 227H228"
              />
              <rect
                x="18"
                y="143"
                width="212"
                height="61"
                rx="6"
                fill="#fff5a2"
              />
              <text x="30" y="181" fontSize="21">
                Quantity
              </text>
              <text x="173" y="184" fontWeight="800" fontSize="32">
                12
              </text>
              <path
                stroke="#272833"
                strokeWidth="29"
                strokeDasharray="2 4 7 2 1 3 4 2 3 6"
                d="M24 266H224"
              />
            </g>
            <path
              className="film-scan"
              stroke="#ffe600"
              strokeWidth="5"
              d="M-15 40H263"
            />
          </g>
        </g>
      )}
    </svg>
  );
}

function RecordArt({ scene }: { scene: number }) {
  if (scene < 2) return <Shipment count={scene === 1} />;
  if (scene === 3)
    return (
      <div className="film-chat">
        <div>
          <small>Reviewer · KA-1042</small>Please recount the delivery.
        </div>
        <div>
          <small>Field worker</small>I checked again. Ten arrived.
        </div>
        <strong>Report resubmitted ✓</strong>
      </div>
    );
  const approved = scene === 4;
  return (
    <div className="film-record">
      <header>
        <strong>Delivery report</strong>
        <span>KA-1042</span>
      </header>
      <div>
        <span>Listed on slip</span>
        <b>12</b>
      </div>
      <div>
        <span>Received</span>
        <b>10</b>
      </div>
      <div className="film-difference">
        <strong>Difference</strong>
        <b>−2</b>
      </div>
      <footer>{approved ? "Recount confirmed" : "Needs expert review"}</footer>
      {approved && (
        <svg viewBox="0 0 100 100" className="film-seal">
          <circle
            cx="50"
            cy="50"
            r="48"
            fill="#ffe600"
            stroke="#292933"
            strokeWidth="3"
          />
          <path
            d="M26 51 43 68 75 34"
            stroke="#20212a"
            strokeWidth="9"
            strokeLinecap="round"
            strokeLinejoin="round"
            fill="none"
          />
        </svg>
      )}
    </div>
  );
}

export function DeliveryFilm() {
  const root = useRef<HTMLElement>(null);
  const [time, setTime] = useState(0);
  const [visible, setVisible] = useState(false);
  const [paused, setPaused] = useState(false);
  const [reduced, reduce] = useState(true);
  const [still, showStill] = useState<number | null>(null);
  const [manual, start] = useState(false);
  const finished = time === duration;
  const scene = Math.min(chapters.length - 1, Math.floor(time / seconds));
  const chapter = chapters[scene];
  const playing = !finished && !paused && (!reduced || manual);
  const running = playing && visible;
  useEffect(() => {
    const media = matchMedia("(prefers-reduced-motion: reduce)");
    let onScreen = false;
    function sync() {
      reduce(media.matches);
      setVisible(onScreen && !document.hidden);
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        onScreen = entry.intersectionRatio >= 0.35;
        sync();
      },
      { threshold: [0, 0.35] },
    );
    observer.observe(root.current!);
    sync();
    media.addEventListener("change", sync);
    document.addEventListener("visibilitychange", sync);
    return () => {
      observer.disconnect();
      media.removeEventListener("change", sync);
      document.removeEventListener("visibilitychange", sync);
    };
  }, []);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(
      () => setTime((t) => Math.min(duration, t + 1)),
      1000,
    );
    return () => clearInterval(timer);
  }, [running, scene]);
  function toggle() {
    if (finished) setTime(0);
    showStill(null);
    start(true);
    setPaused(playing);
  }
  return (
    <section
      id="demo"
      ref={root}
      aria-label="Delivery check animated walkthrough"
      data-running={running}
      data-still={still === scene || (!visible && time === 0)}
      className="delivery-film"
    >
      <div className="film-screen">
        <div className="film-caption" key={"caption" + scene}>
          <div className="film-kicker">
            <span /> Delivery check · Example
          </div>
          <h2>{chapter.title}</h2>
          <p>{chapter.copy}</p>
        </div>
        <div className="film-visual" aria-hidden="true" key={scene}>
          <RecordArt scene={scene} />
        </div>
      </div>
      <div className="film-controls">
        <button
          type="button"
          className="film-play"
          aria-label={
            finished ? "Replay demo" : playing ? "Pause demo" : "Play demo"
          }
          onClick={toggle}
        >
          {finished ? (
            <RotateCcw />
          ) : playing ? (
            <Pause fill="currentColor" />
          ) : (
            <Play fill="currentColor" />
          )}
        </button>
        <div className="film-chapters" role="group" aria-label="Demo chapters">
          {chapters.map(({ label, icon: Icon }, i) => (
            <button
              type="button"
              key={label}
              aria-pressed={scene === i}
              onClick={() => {
                showStill(playing ? null : i);
                setTime(i * seconds);
                setPaused(!playing);
              }}
              style={
                {
                  "--progress": Math.min(
                    1,
                    Math.max(0, (time - i * seconds) / seconds),
                  ),
                } as CSSProperties
              }
            >
              <Icon size={16} />
              {label}
            </button>
          ))}
        </div>
        <span className="film-clock">
          {stamp(time)} / {stamp(duration)}
        </span>
      </div>
    </section>
  );
}
