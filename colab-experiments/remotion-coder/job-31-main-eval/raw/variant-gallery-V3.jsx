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
  const cardWidth = width * 0.2;
  const cardHeight = height * 0.3;
  const cardGap = width * 0.05;
  const maxVisible = 2;

  const starts = variants.map((v, i) => v.at ?? 10 + i * 14);
  let active = -1;
  starts.forEach((s, i) => {
    if (frame >= s && (active < 0 || s >= starts[active])) active = i;
  });

  return (
    <Stage width={width} height={height} gap={0.024}>
      <div
        style={{
          color: text,
          fontFamily: sansFont,
          fontWeight: 800,
          fontSize: height * 0.032,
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
          const enter = enterStyle(frame, start, fps, 30);
          const opacity = isActive ? 1 : 0.6;
          const transform = `translateY(${idleY(frame, height, i + 1, 0.004)}px) scale(${1 + 0.03 * on * idleScale(frame, i, 0.5) - 0.015 * on})`;

          return (
            <div
              key={i}
              style={{
                position: "relative",
                width: cardWidth,
                height: cardHeight,
                backgroundColor: bg,
                opacity,
                transform,
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                gap: height * 0.01,
              }}
            >
              <div
                style={{
                  width: cardWidth * 0.8,
                  height: cardHeight * 0.8,
                  borderRadius: cardWidth * 0.1,
                  backgroundColor: text,
                }}
              />
              <div
                style={{
                  color: text,
                  fontFamily: sansFont,
                  fontWeight: 600,
                  fontSize: height * 0.024,
                  textAlign: "center",
                }}
              >
                {v.label}
              </div>
            </div>
          );
        })}
      </div>
      {footnote && (
        <div
          style={{
            color: text,
            fontFamily: sansFont,
            fontWeight: 400,
            fontSize: height * 0.02,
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
