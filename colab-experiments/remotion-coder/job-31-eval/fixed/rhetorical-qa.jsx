import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { sansFont } from "../../ReproVideo.jsx";
import { Stage } from "../Stage.jsx";
import { CLAMP, idleY, idleScale, enterStyle } from "../motion.js";

export const RhetoricalQA = ({ width, height, params = {}, palette = {} }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { question, answer, answerAt = 24 } = params;
  const text = palette.text || "#FFFFFF";
  const highlight = palette.highlight || "#FACC15";

  const questionOpacity = interpolate(frame, [0, 10, 15], [0, 1, 0], CLAMP);
  const answerOpacity = interpolate(frame, [answerAt - 5, answerAt, answerAt + 5], [0, 1, 0], CLAMP);
  const answerScale = interpolate(frame, [answerAt - 5, answerAt, answerAt + 5], [0.9, 1, 0.9], CLAMP);

  return (
    <Stage width={width} height={height} gap={0.024}>
      <div
        style={{
          ...enterStyle(frame, 0, fps, 14),
          transform: `translateY(${idleY(frame, height, 1, 0.004)}px)`,
          color: text,
          fontFamily: sansFont,
          fontWeight: 400,
          fontSize: height * 0.05,
          fontStyle: "italic",
          opacity: questionOpacity,
          textAlign: "center",
        }}
      >
        {question}
      </div>
      <div
        style={{
          ...enterStyle(frame, answerAt, fps, 14),
          transform: `translateY(${idleY(frame, height, 2, 0.004)}px) scale(${answerScale})`,
          color: highlight,
          fontFamily: sansFont,
          fontWeight: 800,
          fontSize: height * 0.06,
          opacity: answerOpacity,
          textAlign: "center",
        }}
      >
        {answer}
      </div>
    </Stage>
  );
};
