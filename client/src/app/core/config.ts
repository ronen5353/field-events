// Backend address. Local runs use the default; a hosted build injects its own at build time:
//   ng build --define "__API_URL__='https://<server-host>'"   (see the "build:vercel" npm script)
// WebSocket URL is derived from it: http -> ws, https -> wss.
declare const __API_URL__: string | undefined;

export const API_URL: string =
  (typeof __API_URL__ !== 'undefined' && __API_URL__ ? __API_URL__ : 'http://localhost:8000').replace(/\/+$/, '');
export const WS_URL = API_URL.replace(/^http/, 'ws') + '/ws';
