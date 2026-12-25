import { interpolate, useCurrentFrame, useVideoConfig, spring } from "remotion";
import { Stage } from "../Stage.jsx";
import { CLAMP, idleY, idleScale, enterStyle } from "../motion.js";

export const SourceReveal = ({ width, height, params = {}, palette = {} }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { sourceLabel, resultLabel, transformAt = 20, note } = params;
  const text = palette.text || "#FFFFFF";
  const highlight = palette.highlight || "#FACC15";

  const sourceOpacity = frame < transformAt ? 1 : 0;
  const resultOpacity = frame >= transformAt ? 1 : 0;
  const transformProgress = frame >= transformAt ? spring({ frame: frame - transformAt, fps, config: { damping: 13 } }) : 0;

  const sourceScale = interpolate(transformProgress, [0, 1], [1, 0.8], CLAMP);
  const resultScale = interpolate(transformProgress, [0, 1], [0.8, 1], CLAMP);
  const resultY = interpolate(transformProgress, [0, 1], [0, -10], CLAMP);

  return (
    <Stage width={width} height={height} gap={0.024}>
      <div
        style={{
          opacity: sourceOpacity,
          transform: `scale(${sourceScale}) translateY(${idleY(frame, height, 1, 0.004)}px)`,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          gap: height * 0.01,
        }}
      >
        <div
          style={{
            width: width * 0.2,
            height: width * 0.2,
            borderRadius: width * 0.1,
            backgroundColor: "#CCCCCC",
          }}
        />
        <div
          style={{
            color: text,
            fontFamily: "sans-serif",
            fontSize: height * 0.03,
            textAlign: "center",
          }}
        >
          {sourceLabel}
        </div>
      </div>
      <div
        style={{
          opacity: resultOpacity,
          transform: `scale(${resultScale}) translateY(${resultY}px) translateY(${idleY(frame, height, 2, 0.004)}px)`,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          gap: height * 0.01,
        }}
      >
        <div
          style={{
            width: width * 0.2,
            height: width * 0.2,
            borderRadius: width * 0.1,
            backgroundColor: "#000000",
            position: "relative",
          }}
        >
          <div
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              width: "100%",
              height: "100%",
              background: `radial-gradient(circle, ${highlight} 0%, transparent 50%)`,
              opacity: 0.5,
              transform: `scale(${interpolate(transformProgress, [0, 1], [0, 1], CLAMP)})`,
            }}
          />
        </div>
        <div
          style={{
            color: text,
            fontFamily: "sans-serif",
            fontSize: height * 0.03,
            textAlign: "center",
          }}
        >
          {resultLabel}
        </div>
      </div>
      {note && (
        <div
          style={{
            opacity: resultOpacity,
            transform: `translateY(${idleY(frame, height, 3, 0.004)}px)`,
            color: text,
            fontFamily: "sans-serif",
            fontSize: height * 0.02,
            textAlign: "center",
            marginTop: height * 0.01,
          }}
        >
          {note}
        </div>
      )}
    </Stage>
  );
};
