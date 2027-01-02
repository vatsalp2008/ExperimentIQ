import { WS_BASE } from "./api";

const RETRY_MS = 3000;

// Says when the results were calculated (`onBuild`): right away, and again after every new
// build. While the API is away, it keeps trying to get through (`onConnection`).
export function watchBuilds(
  onBuild: (builtAt: string) => void, onConnection: (isUp: boolean) => void,
) {
  const socket = new WebSocket(`${WS_BASE}/ws/updates`);
  socket.onopen = () => onConnection(true);
  socket.onmessage = (event) => onBuild(JSON.parse(event.data).built_at);
  socket.onclose = () => {
    onConnection(false);
    setTimeout(() => watchBuilds(onBuild, onConnection), RETRY_MS);
  };
}
