"use client";

import { useActionState } from "react";
import { createLinkBatch, type LinkBatchState } from "../actions";

export function PasteForm() {
  const [state, action, pending] = useActionState<LinkBatchState, FormData>(createLinkBatch, {});
  return (
    <form action={action} className="card space-y-3">
      <label className="label" htmlFor="links-text">Paste job links: one per line, or any text that contains them</label>
      <textarea
        id="links-text" name="text" required className="input min-h-48 font-mono text-xs"
        defaultValue={state.text ?? ""}
        placeholder={"Internships\n1. https://www.linkedin.com/jobs/view/…\n2. https://job-boards.greenhouse.io/…/jobs/…"}
      />
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
        <label className="flex items-center gap-1.5"><input type="checkbox" name="auto_apply" defaultChecked /> Apply after reading each job</label>
        <label className="flex items-center gap-1.5"><input type="checkbox" name="dry_run" /> Dry run (fill the forms, never submit)</label>
        <label className="flex items-center gap-1.5"><input type="checkbox" name="force" /> Include links I pasted before</label>
      </div>
      <button className="btn disabled:opacity-50" disabled={pending}>{pending ? "Reading links…" : "Apply to these links"}</button>
      {!pending && state.error && <p className="text-sm text-rose-600" role="alert">{state.error}</p>}
      <p className="text-xs text-slate-500">
        Headings above links (like &quot;Internships&quot;) become tags. LinkedIn links are opened slowly in your runner&apos;s Chrome, within the
        daily cap in Settings; Easy-Apply-only jobs are skipped for now. Every application still goes through the submit gate.
      </p>
    </form>
  );
}
