import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { sansFont } from "../../ReproVideo.jsx";
import { Stage } from "../Stage.jsx";
import { CLAMP, idleY, idleScale, enterStyle } from "../motion.js";

export const VariantGallery = ({ width, height, params = {}, palette = {} }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { sourceLabel, variants = [], footnote } = params;
  const text = palette.text || "#FFFFFF";
  const bg = palette.bg || "#000000";
  const highlight = palette.highlight || "#FACC15";
  const boxW = width * 0.84;
  const boxH = height * 0.2;
  const cardGap = width * 0.05;

  const starts = variants.map((v, i) => v.at ?? 10 + i * 14);
  let active = -1;
  starts.forEach((s, i) => {
    if (frame >= s && (active < 0 || s >= starts[active])) active = i;
  });

  return (
    <Stage width={width} height={height} gap={0.024}>
      <div
        style={{
          color: highlight,
          fontFamily: sansFont,
          fontWeight: 800,
          fontSize: height * 0.04,
          textAlign: "center",
          marginBottom: height * 0.02,
        }}
      >
        {sourceLabel}
      </div>
      <div
        style={{
          display: "flex",
          justifyContent: "center",
          gap: cardGap,
        }}
      >
        {variants.map((v, i) => {
          const start = starts[i];
          const isActive = i === active;
          const enter = enterStyle(frame, start, fps, 20);
          const idle = `translateY(${idleY(frame, height, i + 1, 0.004)}px) scale(${1 + 0.03 * idleScale(frame, i, 0.5)})`;
          const cardStyle = {
            width: boxW,
            height: boxH,
            backgroundColor: bg,
            borderRadius: height * 0.02,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            opacity: enter.opacity,
            transform: `${enter.transform} ${idle}`,
            transition: "transform 0.3s ease-out",
          };

          const labelStyle = {
            color: text,
            fontFamily: sansFont,
            fontWeight: 600,
            fontSize: height * 0.03,
            marginTop: height * 0.01,
          };

          return (
            <div key={i} style={cardStyle}>
              <div
                style={{
                  width: boxW * 0.6,
                  height: boxH * 0.6,
                  backgroundColor: isActive ? highlight : text,
                  borderRadius: height * 0.01,
                }}
              />
              <div style={labelStyle}>{v.label}</div>
            </div>
          );
        })}
      </div>
      {footnote && (
        <div
          style={{
            color: text,
            fontFamily: sansFont,
            fontSize: height * 0.03,
            textAlign: "center",
            marginTop: height * 0.02,
          }}
        >
          {footnote}
        </div>
      )}
    </Stage>
  );
};
