import { readFileSync } from "node:fs";
import { request } from "node:http";
import { createServer } from "node:https";
import { pipeline } from "node:stream";

const [certificate, key] = process.argv.slice(2);
const frontend = 3001;
const backend = 8000;

function forwardedHeaders(incoming) {
  return {
    ...incoming.headers,
    "x-forwarded-for": incoming.socket.remoteAddress,
    "x-forwarded-host": incoming.headers.host,
    "x-forwarded-port": "8443",
    "x-forwarded-proto": "https",
  };
}

const server = createServer(
  { cert: readFileSync(certificate), key: readFileSync(key) },
  (incoming, outgoing) => {
    const path = incoming.url ?? "/";
    const isApi = /^\/api\/v1(?:\/|\?|$)/.test(path);
    const upstream = request({
      hostname: "127.0.0.1",
      port: isApi ? backend : frontend,
      method: incoming.method,
      path,
      headers: forwardedHeaders(incoming),
    }, (response) => {
      if (isApi && response.headers["set-cookie"]) {
        response.headers["set-cookie"] = response.headers["set-cookie"].map((cookie) =>
          /(?:^|;\s*)secure(?:;|$)/i.test(cookie) ? cookie : `${cookie}; Secure`,
        );
      }
      outgoing.writeHead(response.statusCode, response.headers);
      pipeline(response, outgoing, () => {});
    });
    upstream.on("error", () => {
      if (outgoing.headersSent) {
        outgoing.destroy();
      } else {
        outgoing.writeHead(502).end("Local upstream unavailable");
      }
    });
    outgoing.on("close", () => upstream.destroy());
    incoming.pipe(upstream);
  },
);

server.on("upgrade", (incoming, socket, head) => {
  const upstream = request({
    hostname: "127.0.0.1",
    port: frontend,
    path: incoming.url,
    headers: forwardedHeaders(incoming),
  });
  upstream.on("upgrade", (response, upstreamSocket, upstreamHead) => {
    socket.write([
      `HTTP/1.1 ${response.statusCode} ${response.statusMessage}`,
      ...Object.entries(response.headers).map(([name, value]) => `${name}: ${value}`),
      "", "",
    ].join("\r\n"));
    upstreamSocket.write(head);
    socket.write(upstreamHead);
    socket.pipe(upstreamSocket).pipe(socket);
    socket.on("close", () => upstreamSocket.destroy());
    upstreamSocket.on("close", () => socket.destroy());
    upstreamSocket.on("error", () => socket.destroy());
  });
  socket.on("error", () => upstream.destroy());
  socket.on("close", () => upstream.destroy());
  upstream.on("response", (response) => {
    response.resume();
    socket.end();
  });
  upstream.on("error", () => socket.destroy());
  upstream.end();
});

server.listen(8443, "0.0.0.0", () => {
  console.log("Local HTTPS listening on port 8443");
});
