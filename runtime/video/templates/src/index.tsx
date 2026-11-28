import React from 'react';
import {Composition, registerRoot} from 'remotion';
import {Main} from './Main';

const Root = () => <Composition id="Main" component={Main} width={1280} height={720} fps={30} durationInFrames={150} />;
registerRoot(Root);
