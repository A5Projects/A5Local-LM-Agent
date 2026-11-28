import React from 'react';
import {AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig} from 'remotion';

export const Main = () => {
  const frame = useCurrentFrame();
  const {fps} = useVideoConfig();
  const opacity = interpolate(frame, [0, fps], [0, 1], {extrapolateRight: 'clamp'});
  return <AbsoluteFill style={{backgroundColor: '#131719', justifyContent: 'center', alignItems: 'center', color: '#f0f3f4', fontFamily: 'Arial', fontSize: 64}}>
    <div style={{opacity}}>New composition</div>
  </AbsoluteFill>;
};
