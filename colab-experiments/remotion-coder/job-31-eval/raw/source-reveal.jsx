import { interpolate, useCurrentFrame, useVideoConfig, spring } from "remotion";
import { sansFont } from "../../ReproVideo.jsx";
import { Stage } from "../Stage.jsx";
import { CLAMP, idleY, idleScale, enterStyle } from "../motion.js";

export const SourceReveal = ({ width, height, params = {}, palette = {} }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { sourceLabel, resultLabel, transformAt = 20, note } = params;
  const text = palette.text || "#FFFFFF";
  const highlight = palette.highlight || "#FACC15";
  const bg = palette.bg || "#000000";

  const sourceIconSize = height * 0.2;
  const resultIconSize = height * 0.25;
  const labelFontSize = height * 0.04;
  const noteFontSize = height * 0.03;

  const transformProgress = interpolate(frame, [transformAt, transformAt + 20], [0, 1], CLAMP);
  const springProgress = spring({ frame: frame - transformAt, fps, config: { damping: 15 } });

  const sourceOpacity = frame < transformAt ? 1 : 0;
  const resultOpacity = frame < transformAt ? 0 : 1;

  const sourceTransform = `translateY(${idleY(frame, height, 1, 0.004)}px) scale(${idleScale(frame, 1, 0.015)})`;
  const resultTransform = `translateY(${idleY(frame, height, 2, 0.004)}px) scale(${1 + 0.03 * springProgress - 0.015 * springProgress})`;

  return (
    <Stage width={width} height={height} gap={0.024}>
      <div
        style={{
          position: "relative",
          width: sourceIconSize,
          height: sourceIconSize,
          opacity: sourceOpacity,
          transform: sourceTransform,
          backgroundColor: bg,
          borderRadius: "50%",
          border: `4px solid ${highlight}`,
        }}
      >
        {/* Ikon sumber (kotak foto) */}
        <div
          style={{
            position: "absolute",
            top: "50%",
            left: "50%",
            width: "50%",
            height: "50%",
            backgroundColor: text,
            transform: "translate(-50%, -50%)",
          }}
        />
      </div>
      <div
        style={{
          position: "relative",
          width: resultIconSize,
          height: resultIconSize,
          opacity: resultOpacity,
          transform: resultTransform,
          backgroundColor: bg,
          borderRadius: "50%",
          border: `4px solid ${highlight}`,
        }}
      >
        {/* Ikon hasil (kotak film/video) */}
        <div
          style={{
            position: "absolute",
            top: "50%",
            left: "50%",
            width: "50%",
            height: "50%",
            backgroundColor: text,
            transform: "translate(-50%, -50%)",
          }}
        />
        {/* Kilau di sekitar ikon hasil */}
        <div
          style={{
            position: "absolute",
            top: "-20%",
            left: "-20%",
            width: "140%",
            height: "140%",
            borderRadius: "50%",
            background: `radial-gradient(circle, rgba(255, 255, 255, 0.2) 0%, rgba(255, 255, 255, 0) 100%)`,
            opacity: springProgress,
          }}
        />
      </div>
      <div
        style={{
          marginTop: height * 0.01,
          color: text,
          fontFamily: sansFont,
          fontSize: labelFontSize,
          textAlign: "center",
        }}
      >
        {frame < transformAt ? sourceLabel : resultLabel}
      </div>
      {note && frame >= transformAt + 20 && (
        <div
          style={{
            marginTop: height * 0.01,
            color: text,
            fontFamily: sansFont,
            fontSize: noteFontSize,
            textAlign: "center",
          }}
        >
          {note}
        </div>
      )}
    </Stage>
  );
};
