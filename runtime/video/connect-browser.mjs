import {createRequire} from 'node:module';
import path from 'node:path';
import HttpsProxyAgent from 'https-proxy-agent';

const require = createRequire(import.meta.url);
const renderer = path.dirname(require.resolve('@remotion/renderer'));
if (require(path.join(renderer, '../package.json')).version !== '4.0.543') {
  throw new Error('Video browser adapter requires pinned Remotion 4.0.543. Run setup-video.bat.');
}
const {HeadlessBrowser} = require(path.join(renderer, 'browser/Browser.js'));
const {Connection} = require(path.join(renderer, 'browser/Connection.js'));
const {NodeWebSocketTransport} = require(path.join(renderer, 'browser/NodeWebSocketTransport.js'));
const {ws: WebSocket} = require(path.join(renderer, 'ws/ws-types.js'));

// Version-pinned adapter: Remotion's public renderer accepts a browser instance,
// but does not expose connection to an already isolated rendering browser.
export async function connectBrowser(endpoint) {
  const socket = new WebSocket(endpoint, [], {
    agent: process.env.HTTP_PROXY ? new HttpsProxyAgent(process.env.HTTP_PROXY) : undefined,
    perMessageDeflate: false,
    maxPayload: 64 * 1024 * 1024,
  });
  await new Promise((resolve, reject) => {
    socket.once('open', resolve);
    socket.once('error', reject);
  });
  const transport = new NodeWebSocketTransport(socket);
  const connection = new Connection(transport);
  const runner = {
    connection, listeners: [], deleteBrowserCaches() {},
    forgetEventLoop: () => transport.forgetEventLoop(),
    rememberEventLoop: () => transport.rememberEventLoop(),
    closeProcess: async () => transport.close(),
  };
  const browser = new HeadlessBrowser({connection, runner, defaultViewport: {width: 1280, height: 720, deviceScaleFactor: 1}});
  await connection.send('Target.setDiscoverTargets', {discover: true});
  return browser;
}
