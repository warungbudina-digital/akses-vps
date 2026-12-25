import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { sansFont } from "../../ReproVideo.jsx";
import { Stage } from "../Stage.jsx";
import { CLAMP, idleY, idleScale, enterStyle } from "../motion.js";

export const RhetoricalQA = ({ width, height, params = {}, palette = {} }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { question, answer, answerAt = 24 } = params;
  const text = palette.text || "#FFFFFF";
  const hi = palette.highlight || "#FACC15";
  const questionColor = interpolate(frame, [0, answerAt], [text, text], CLAMP);
  const answerColor = interpolate(frame, [0, answerAt], [text, hi], CLAMP);
  const questionOpacity = interpolate(frame, [0, answerAt], [1, 0.6], CLAMP);
  const answerOpacity = interpolate(frame, [answerAt, answerAt + 10], [0, 1], CLAMP);
  const answerScale = interpolate(frame, [answerAt, answerAt + 10], [0.9, 1], CLAMP);

  return (
    <Stage width={width} height={height} gap={0.024}>
      <div
        style={{
          ...enterStyle(frame, 0, fps, 20),
          transform: `translateY(${idleY(frame, height, 1, 0.004)}px)`,
          color: questionColor,
          fontFamily: sansFont,
          fontWeight: 600,
          fontSize: height * 0.05,
          fontStyle: "italic",
          textAlign: "center",
          opacity: questionOpacity,
        }}
      >
        {question}
      </div>
      <div
        style={{
          ...enterStyle(frame, answerAt, fps, 20),
          transform: `translateY(${idleY(frame, height, 2, 0.004)}px) scale(${answerScale})`,
          color: answerColor,
          fontFamily: sansFont,
          fontWeight: 800,
          fontSize: height * 0.06,
          textAlign: "center",
          opacity: answerOpacity,
        }}
      >
        {answer}
      </div>
    </Stage>
  );
};
