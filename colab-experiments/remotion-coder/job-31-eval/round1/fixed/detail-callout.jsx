import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { Stage } from "../Stage.jsx";
import { CLAMP, idleY, idleScale, enterStyle } from "../motion.js";

export const DetailCallout = ({ width, height, params = {}, palette = {} }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { title, callouts = [], footnote } = params;
  const text = palette.text || "#FFFFFF";
  const highlight = palette.highlight || "#FACC15";
  const background = palette.background || "#000000";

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
            fontFamily: "sans-serif",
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
          width: "100%",
          height: "100%",
          backgroundColor: background,
          borderRadius: "8px",
          overflow: "hidden",
        }}
      >
        <svg width="100%" height="100%">
          <defs>
            <linearGradient id="grad1" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" style={{ stopColor: "#333", stopOpacity: 1 }} />
              <stop offset="100%" style={{ stopColor: "#000", stopOpacity: 1 }} />
            </linearGradient>
          </defs>
          <rect x="0" y="0" width="100%" height="100%" fill="url(#grad1)" />
        </svg>
        {callouts.map((c, i) => {
          const start = starts[i];
          const isActive = i === active;
          const dim = !isActive && frame >= start ? 1 - 0.4 * dimAmount : 1;
          const enter = enterStyle(frame, start, fps, 30);
          return (
            <div
              key={i}
              style={{
                position: "absolute",
                left: `${c.x * 100}%`,
                top: `${c.y * 100}%`,
                transform: `translate(-50%, -50%)`,
                opacity: enter.opacity * dim,
              }}
            >
              <div
                style={{
                  position: "absolute",
                  left: "-10px",
                  top: "50%",
                  transform: "translateY(-50%)",
                  width: "10px",
                  height: "10px",
                  backgroundColor: highlight,
                  borderRadius: "50%",
                }}
              />
              <div
                style={{
                  position: "absolute",
                  left: "-20px",
                  top: "50%",
                  transform: "translateY(-50%)",
                  width: "20px",
                  height: "2px",
                  backgroundColor: highlight,
                  transformOrigin: "left center",
                  transform: `rotate(${isActive ? 0 : 180}deg)`,
                }}
              />
              <div
                style={{
                  position: "absolute",
                  left: "10px",
                  top: "50%",
                  transform: "translateY(-50%)",
                  color: text,
                  fontFamily: "sans-serif",
                  fontSize: height * 0.02,
                  whiteSpace: "nowrap",
                  opacity: enter.opacity * dim,
                }}
              >
                {c.label}
              </div>
            </div>
          );
        })}
      </div>
      {footnote && (
        <div
          style={{
            position: "absolute",
            bottom: height * 0.02,
            left: width * 0.02,
            right: width * 0.02,
            color: text,
            fontFamily: "sans-serif",
            fontSize: height * 0.02,
            textAlign: "center",
          }}
        >
          {footnote}
        </div>
      )}
    </Stage>
  );
};
