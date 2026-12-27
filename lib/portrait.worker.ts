import { portrait } from "./portrait";
import type { Profession } from "./professions";

type Frame = Parameters<ReturnType<typeof portrait>>;
let canvas: OffscreenCanvas;
let render: ReturnType<typeof portrait>;

self.onmessage = ({ data }: MessageEvent<{ size: number; role: Profession; frame: Frame }>) => {
  if (!render) {
    canvas = new OffscreenCanvas(data.size, data.size);
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Offscreen drawing unavailable");
    render = portrait(context, data.size, data.role);
  }
  render(...data.frame);
  const image = canvas.transferToImageBitmap();
  self.postMessage(image, { transfer: [image] });
};
