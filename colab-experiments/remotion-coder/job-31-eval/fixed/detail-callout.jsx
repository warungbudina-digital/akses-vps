import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { sansFont } from "../../ReproVideo.jsx";
import { Stage } from "../Stage.jsx";
import { CLAMP, idleY, idleScale, enterStyle } from "../motion.js";

export const DetailCallout = ({ width, height, params = {}, palette = {} }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { title, callouts = [], footnote } = params;
  const text = palette.text || "#FFFFFF";
  const highlight = palette.highlight || "#FACC15";
  const ok = palette.ok || "#22C55E";
  const bad = palette.bad || "#F97316";

  const starts = callouts.map((c, i) => c.at ?? 10 + i * 14);
  let active = -1;
  starts.forEach((s, i) => {
    if (frame >= s && (active < 0 || s >= starts[active])) active = i;
  });
  const sinceActive = active >= 0 ? frame - starts[active] : 0;
  const dimAmount = active >= 0 ? interpolate(sinceActive, [0, 12], [0, 1], CLAMP) : 0;

  return (
    <Stage width={width} height={height} gap={0.024}>
      {title && (
        <div
          style={{
            ...enterStyle(frame, 0, fps, 14),
            transform: `translateY(${idleY(frame, height, 9, 0.004)}px)`,
            color: highlight,
            fontFamily: sansFont,
            fontWeight: 800,
            fontSize: height * 0.04,
            letterSpacing: "0.14em",
            textTransform: "uppercase",
            textAlign: "center",
            opacity: interpolate(frame, [0, 10], [0, 1], CLAMP),
          }}
        >
          {title}
        </div>
      )}
      <div
        style={{
          position: "relative",
          width: width * 0.8,
          height: height * 0.6,
          backgroundColor: "#333",
          borderRadius: width * 0.05,
          overflow: "hidden",
        }}
      >
        <svg width="100%" height="100%" viewBox="0 0 1 1">
          <defs>
            <linearGradient id="grad1" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" style={{ stopColor: "#333", stopOpacity: 1 }} />
              <stop offset="100%" style={{ stopColor: "#000", stopOpacity: 1 }} />
            </linearGradient>
          </defs>
          <rect x="0" y="0" width="1" height="1" fill="url(#grad1)" />
        </svg>
        {callouts.map((c, i) => {
          const start = starts[i];
          const isActive = i === active;
          const enter = enterStyle(frame, start, fps, 30);
          const dim = !isActive && frame >= start ? 1 - 0.4 * dimAmount : 1;
          const on = isActive ? interpolate(frame - start, [0, 10], [0, 1], CLAMP) : 0;
          return (
            <div
              key={i}
              style={{
                position: "absolute",
                left: c.x * width,
                top: c.y * height,
                transform: `translate(-50%, -50%)`,
                opacity: enter.opacity * dim,
              }}
            >
              <div
                style={{
                  position: "absolute",
                  left: "50%",
                  top: "100%",
                  transform: `translateX(-50%)`,
                  color: text,
                  fontFamily: sansFont,
                  fontWeight: 600,
                  fontSize: height * 0.02,
                  textAlign: "center",
                  opacity: on,
                }}
              >
                {c.label}
              </div>
              <div
                style={{
                  position: "absolute",
                  left: "50%",
                  top: "-10px",
                  transform: `translateX(-50%) rotate(${isActive ? 45 : 0}deg)`,
                  width: height * 0.02,
                  height: height * 0.02,
                  backgroundColor: highlight,
                  opacity: on,
                }}
              />
            </div>
          );
        })}
      </div>
      <div
        style={{
          position: "absolute",
          bottom: height * 0.02,
          left: width * 0.02,
          right: width * 0.02,
          color: text,
          fontFamily: sansFont,
          fontSize: height * 0.02,
          textAlign: "center",
        }}
      >
        {footnote}
      </div>
    </Stage>
  );
};
