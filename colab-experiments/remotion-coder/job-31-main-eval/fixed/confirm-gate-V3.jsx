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
  const boxW = width * 0.8;
  const boxH = height * 0.4;
  const buttonW = boxW * 0.4;
  const buttonH = boxH * 0.15;
  const buttonGap = boxW * 0.05;
  const buttonX = (boxW - buttonW - buttonGap) / 2;
  const buttonY = boxH * 0.7;

  const confirmPressed = frame >= confirmAt;
  const dialogOpacity = interpolate(frame, [0, confirmAt - 10, confirmAt, confirmAt + 10], [1, 0, 0, 0], CLAMP);
  const processingOpacity = interpolate(frame, [confirmAt - 10, confirmAt], [0, 1], CLAMP);

  const dot1 = interpolate(frame, [0, 30], [0, 1], CLAMP);
  const dot2 = interpolate(frame, [10, 40], [0, 1], CLAMP);
  const dot3 = interpolate(frame, [20, 50], [0, 1], CLAMP);

  return (
    <Stage width={width} height={height} gap={0.024}>
      <div
        style={{
          position: "absolute",
          width: boxW,
          height: boxH,
          backgroundColor: bg,
          borderRadius: height * 0.02,
          opacity: dialogOpacity,
          transform: `translateY(${idleY(frame, height, 1, 0.004)}px)`,
        }}
      >
        <div
          style={{
            position: "absolute",
            top: height * 0.05,
            left: width * 0.05,
            right: width * 0.05,
            color: text,
            fontFamily: sansFont,
            fontWeight: 600,
            fontSize: height * 0.04,
            textAlign: "center",
          }}
        >
          {question}
        </div>
        <div
          style={{
            position: "absolute",
            bottom: buttonY,
            left: buttonX,
            width: buttonW,
            height: buttonH,
            backgroundColor: ok,
            borderRadius: height * 0.01,
            opacity: confirmPressed ? 0 : 1,
            transform: `translateY(${idleY(frame, height, 2, 0.004)}px) scale(${1 + 0.03 * idleScale(frame, 2, 0.5)})`,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            color: text,
            fontFamily: sansFont,
            fontWeight: 600,
            fontSize: height * 0.03,
            cursor: "pointer",
          }}
        >
          {confirmLabel}
        </div>
        <div
          style={{
            position: "absolute",
            bottom: buttonY,
            right: buttonX,
            width: buttonW,
            height: buttonH,
            backgroundColor: text,
            borderRadius: height * 0.01,
            opacity: confirmPressed ? 0 : 1,
            transform: `translateY(${idleY(frame, height, 3, 0.004)}px) scale(${1 + 0.03 * idleScale(frame, 3, 0.5)})`,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            color: bg,
            fontFamily: sansFont,
            fontWeight: 600,
            fontSize: height * 0.03,
            cursor: "pointer",
          }}
        >
          Batal
        </div>
      </div>
      <div
        style={{
          position: "absolute",
          width: boxW,
          height: boxH,
          opacity: processingOpacity,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          gap: height * 0.02,
        }}
      >
        <div
          style={{
            display: "flex",
            gap: width * 0.02,
          }}
        >
          <div
            style={{
              width: height * 0.02,
              height: height * 0.02,
              borderRadius: "50%",
              backgroundColor: text,
              opacity: dot1,
            }}
          />
          <div
            style={{
              width: height * 0.02,
              height: height * 0.02,
              borderRadius: "50%",
              backgroundColor: text,
              opacity: dot2,
            }}
          />
          <div
            style={{
              width: height * 0.02,
              height: height * 0.02,
              borderRadius: "50%",
              backgroundColor: text,
              opacity: dot3,
            }}
          />
        </div>
        {processingLabel && (
          <div
            style={{
              color: text,
              fontFamily: sansFont,
              fontWeight: 600,
              fontSize: height * 0.03,
            }}
          >
            {processingLabel}
          </div>
        )}
      </div>
    </Stage>
  );
};
