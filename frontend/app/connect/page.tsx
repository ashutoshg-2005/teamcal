"use client";
import { useEffect, useState } from "react";
import { api, type Me } from "../api";

export default function Connect() {
  const [me, setMe] = useState<Me | null>(null);
  const [key, setKey] = useState("");
  const [base, setBase] = useState("");

  useEffect(() => {
    setBase(process.env.NEXT_PUBLIC_API_URL || `${location.origin}/api`);
    api<Me>("/me").then(setMe, () => (location.href = "/"));
  }, []);

  const generate = async () => {
    if (me?.has_api_key && !confirm("This replaces your current key; Claude will need the new one. Continue?")) return;
    setKey((await api<{ api_key: string }>("/me/api-key", { method: "POST" })).api_key);
  };

  const url = `${base}/mcp`;
  const desktop = JSON.stringify({
    mcpServers: {
      "team-calendar": {
        command: "npx",
        args: ["-y", "mcp-remote", url, "--header", "Authorization:${AUTH}"],
        env: { AUTH: `Bearer ${key || "<your key>"}` },
      },
    },
  }, null, 2);

  return (
    <main className="page">
      <a href="/">← Back to calendar</a>
      <h1>Connect Claude to the team calendar</h1>
      <p className="muted">
        Your personal key lets Claude add, move and cancel events as <b>{me?.email ?? "you"}</b>.
        It is shown once and stored only as a hash; generating a new one revokes the old one.
      </p>
      <button type="button" className="primary" onClick={generate}>{me?.has_api_key ? "Regenerate key" : "Generate key"}</button>

      {key && (
        <>
          <h2>claude.ai or Claude Desktop (custom connector)</h2>
          <ol>
            <li>Settings → Connectors → <b>Add custom connector</b>.</li>
            <li>Name it “Team Calendar” and paste this URL:</li>
          </ol>
          <pre className="copy">{`${url}?key=${key}`}</pre>
          <h2>Claude Desktop (local config, key in an env var)</h2>
          <p className="muted">Add to <code>claude_desktop_config.json</code>:</p>
          <pre className="copy">{desktop}</pre>
          <p className="muted">Then upload the <code>shared-calendar</code> skill (Settings → Capabilities → Skills) from the repo’s <code>skill/</code> folder.</p>
        </>
      )}
    </main>
  );
}
