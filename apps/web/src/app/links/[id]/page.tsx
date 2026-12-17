import Link from "next/link";
import { api } from "@/lib/api";
import type { LinkBatch, LinkItem } from "@/lib/types";
import { Badge, ErrorBox } from "@/components/ui";
import { ago } from "@/lib/format";
import { linkItemAction } from "../../actions";

const ACTIVE = new Set(["new", "resolving", "resolved", "queued", "in_progress", "submitting"]);
const RETRYABLE = new Set(["failed", "skipped", "resolving"]);
const APP_RETRYABLE = new Set(["failed", "skipped", "cancelled", "expired"]); // the application stopped: run it again

function host(url: string): string {
  try {
    return new URL(url).host.replace(/^www\./, "");
  } catch {
    return url.slice(0, 40);
  }
}

function ItemRow({ it, batchId }: { it: LinkItem; batchId: string }) {
  return (
    <tr>
      <td className="text-slate-400">{it.position + 1}</td>
      <td className="max-w-md">
        {it.job ? <div className="font-medium">{it.job.title} <span className="font-normal text-slate-500">· {it.job.company}</span></div> : null}
        <a className="link break-all text-xs" href={it.url} target="_blank" rel="noreferrer">{host(it.url)}</a>
        {it.tags.length > 0 && <span className="ml-2 text-xs text-slate-400">{it.tags.join(" › ")}</span>}
      </td>
      <td>{it.link_type}{it.apply_family && it.apply_family !== it.link_type ? ` → ${it.apply_family}` : ""}</td>
      <td>
        <Badge tone={it.state}>{it.state.replaceAll("_", " ")}</Badge>
        {it.application?.dry_run && <span className="ml-1 text-xs text-slate-400">dry run</span>}
        {it.resolved.via && <div className="text-xs text-slate-400">read via {it.resolved.via.replaceAll("_", " ")}</div>}
      </td>
      <td className="max-w-sm text-xs text-slate-600 dark:text-slate-400">{it.reason}</td>
      <td className="whitespace-nowrap text-right">
        {it.application && <Link className="link mr-2 text-sm" href={`/applications/${it.application.id}`}>application</Link>}
        {(RETRYABLE.has(it.item_state) || (it.item_state === "applying" && APP_RETRYABLE.has(it.application?.state ?? ""))) && (
          <form action={linkItemAction} className="inline">
            <input type="hidden" name="id" value={it.id} /><input type="hidden" name="batch_id" value={batchId} />
            <button name="action" value="retry" className="text-sm text-indigo-600 hover:underline">{it.application?.dry_run ? "apply for real" : "retry"}</button>
          </form>
        )}
        {!["skipped", "duplicate", "applying"].includes(it.item_state) && (
          <form action={linkItemAction} className="ml-2 inline">
            <input type="hidden" name="id" value={it.id} /><input type="hidden" name="batch_id" value={batchId} />
            <button name="action" value="skip" className="text-sm text-slate-500 hover:underline">skip</button>
          </form>
        )}
      </td>
    </tr>
  );
}

export default async function LinkBatchPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let batch: LinkBatch;
  try {
    batch = await api<LinkBatch>(`/api/v1/links/batches/${id}`);
  } catch (e) {
    return <ErrorBox error={e} />;
  }
  const working = batch.items.some((i) => ACTIVE.has(i.state));
  return (
    <div className="space-y-4">
      {/* plain refresh while links are still being read or applied to; no client JS needed */}
      {working && <meta httpEquiv="refresh" content="10" />}
      <div className="flex flex-wrap items-baseline gap-3">
        <h1>Pasted links</h1>
        <span className="text-sm text-slate-500">{batch.items.length} links · {ago(batch.created_at)}{batch.options.dry_run ? " · dry run" : ""}</span>
        <Link className="link text-sm" href="/links">← all pastes</Link>
      </div>
      <div className="flex flex-wrap gap-1">
        {Object.entries(batch.summary).map(([state, n]) => <Badge key={state} tone={state}>{n} {state.replaceAll("_", " ")}</Badge>)}
        {working && <span className="ml-2 text-xs text-slate-400">updating every 10s…</span>}
      </div>
      <div className="card overflow-x-auto">
        <table className="table">
          <thead><tr><th>#</th><th>Job</th><th>Site</th><th>State</th><th>Why</th><th /></tr></thead>
          <tbody>{batch.items.map((it) => <ItemRow key={it.id} it={it} batchId={batch.id} />)}</tbody>
        </table>
      </div>
    </div>
  );
}
