import Link from "next/link";
import { api } from "@/lib/api";
import type { LinkBatchRow, LinkHealthRow } from "@/lib/types";
import { Badge, Empty, ErrorBox } from "@/components/ui";
import { ago } from "@/lib/format";
import { PasteForm } from "./paste-form";

const num = (v: number | null, suffix = "") => (v === null ? "—" : `${v}${suffix}`);

function Health({ rows }: { rows: LinkHealthRow[] }) {
  if (rows.length === 0) return null;
  return (
    <>
      <div className="flex items-baseline gap-3">
        <h2>Link apply health <span className="text-sm font-normal text-slate-500">· last 30 days, per site</span></h2>
        <a className="link text-sm" href="/api/links-health?days=30">CSV</a>
      </div>
      <div className="card overflow-x-auto">
        <table className="table">
          <thead>
            <tr>
              <th>Site</th><th title="links pasted (not counting repeats)">Links</th><th title="job details read">Read</th>
              <th title="application attempts">Tried</th><th title="reached review / end of a dry run">Reached review</th>
              <th title="reached review with no question, login or code from you">Unattended</th>
              <th>Your steps / app</th><th>AI cost / app</th><th>Minutes</th><th>Top reasons it stopped</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.family}>
                <td className="font-medium">{r.family}</td>
                <td>{r.links}</td>
                <td>{r.resolved}</td>
                <td>{r.attempts}</td>
                <td>{r.reached_review}</td>
                <td>{num(r.unattended_pct, "%")}</td>
                <td>{num(r.human_steps_per_app)}</td>
                <td>{r.cost_per_app === null ? "—" : `$${r.cost_per_app.toFixed(3)}`}</td>
                <td>{num(r.median_minutes)}</td>
                <td className="text-xs text-slate-500">{r.top_failures.join(" · ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

export default async function Links() {
  let rows: LinkBatchRow[];
  let health: LinkHealthRow[];
  try {
    [rows, health] = await Promise.all([
      api<LinkBatchRow[]>("/api/v1/links/batches?limit=30"),
      api<LinkHealthRow[]>("/api/v1/links/health?days=30"),
    ]);
  } catch (e) {
    return <ErrorBox error={e} />;
  }
  return (
    <div className="space-y-4">
      <h1>Apply to links</h1>
      <PasteForm />
      <h2>Recent pastes</h2>
      {rows.length === 0 ? <Empty>Nothing pasted yet.</Empty> : (
        <div className="card overflow-x-auto">
          <table className="table">
            <thead><tr><th>Pasted</th><th>Links</th><th>Progress</th><th>Mode</th></tr></thead>
            <tbody>
              {rows.map((b) => (
                <tr key={b.id}>
                  <td><Link className="link" href={`/links/${b.id}`}>{ago(b.created_at)}</Link></td>
                  <td>{b.links}</td>
                  <td className="space-x-1">
                    {Object.entries(b.summary).map(([state, n]) => (
                      <Badge key={state} tone={state}>{n} {state.replaceAll("_", " ")}</Badge>
                    ))}
                  </td>
                  <td className="text-slate-500">{b.options.dry_run ? "dry run" : b.options.auto_apply === false ? "read only" : "apply"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Health rows={health} />
    </div>
  );
}
