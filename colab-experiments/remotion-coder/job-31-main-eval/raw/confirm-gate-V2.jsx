import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { sansFont } from "../../ReproVideo.jsx";
import { Stage } from "../Stage.jsx";
import { CLAMP, idleY, idleScale, enterStyle, popAt, fadeAt } from "../motion.js";

export const ConfirmGate = ({ width, height, params = {}, palette = {} }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const { question, confirmLabel, confirmAt, processingLabel } = params;
  const text = palette.text || "#FFFFFF";
  const bg = palette.bg || "#000000";
  const ok = palette.ok || "#22C55E";
  const bad = palette.bad || "#F97316";

  const dialogWidth = width * 0.6;
  const dialogHeight = height * 0.3;
  const buttonWidth = dialogWidth * 0.4;
  const buttonHeight = dialogHeight * 0.2;
  const buttonGap = dialogWidth * 0.05;
  const buttonY = dialogHeight * 0.6;
  const processingY = dialogHeight * 0.8;

  const confirmPressed = frame >= confirmAt;
  const dialogOpacity = confirmPressed ? fadeAt(frame, confirmAt - 10, 10) : 1;
  const processingOpacity = confirmPressed ? fadeAt(frame, confirmAt) : 0;

  const buttonScale = confirmPressed ? popAt(frame, confirmAt, fps) : 1;
  const buttonColor = confirmPressed ? ok : text;
  const buttonBorderColor = confirmPressed ? ok : text;

  const processingDotSize = interpolate(frame, [confirmAt, confirmAt + 30], [height * 0.01, height * 0.02], CLAMP);
  const processingDotOpacity = interpolate(frame % 10, [0, 5, 10], [0, 1, 0], CLAMP);

  return (
    <Stage width={width} height={height} gap={0.024}>
      <div
        style={{
          position: "relative",
          width: dialogWidth,
          height: dialogHeight,
          backgroundColor: bg,
          borderRadius: height * 0.02,
          padding: height * 0.02,
          opacity: dialogOpacity,
          transform: `translateY(${idleY(frame, height, 1, 0.004)}px)`,
        }}
      >
        <div
          style={{
            fontFamily: sansFont,
            fontSize: height * 0.04,
            color: text,
            textAlign: "center",
            marginBottom: height * 0.02,
          }}
        >
          {question}
        </div>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            gap: buttonGap,
          }}
        >
          <div
            style={{
              width: buttonWidth,
              height: buttonHeight,
              backgroundColor: bg,
              border: `2px solid ${buttonBorderColor}`,
              borderRadius: height * 0.01,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: buttonColor,
              fontFamily: sansFont,
              fontSize: height * 0.03,
              transform: `scale(${buttonScale})`,
            }}
          >
            {confirmLabel}
          </div>
          <div
            style={{
              width: buttonWidth,
              height: buttonHeight,
              backgroundColor: bg,
              border: `2px solid ${text}`,
              borderRadius: height * 0.01,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: text,
              fontFamily: sansFont,
              fontSize: height * 0.03,
            }}
          >
            Batal
          </div>
        </div>
        {confirmPressed && (
          <div
            style={{
              position: "absolute",
              top: processingY,
              left: 0,
              right: 0,
              textAlign: "center",
              color: text,
              fontFamily: sansFont,
              fontSize: height * 0.03,
              opacity: processingOpacity,
            }}
          >
            {processingLabel}
            <div
              style={{
                marginTop: height * 0.01,
                display: "inline-block",
                width: processingDotSize,
                height: processingDotSize,
                borderRadius: "50%",
                backgroundColor: text,
                opacity: processingDotOpacity,
              }}
            />
          </div>
        )}
      </div>
    </Stage>
  );
};
