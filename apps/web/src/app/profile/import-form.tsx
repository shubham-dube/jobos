"use client";

import { useActionState } from "react";
import { importProfile, type ImportState } from "../actions";

export function ImportForm() {
  const [state, action, pending] = useActionState<ImportState, FormData>(importProfile, {});
  return (
    <form action={action} className="space-y-2">
      <label className="label">Import from a resume (PDF) or paste your master profile document</label>
      <input type="file" name="file" accept=".pdf,.txt,.md" className="text-sm" />
      <textarea name="text" className="input min-h-32" placeholder="…or paste text / markdown here" defaultValue={state.text ?? ""} />
      <button className="btn disabled:opacity-50" disabled={pending}>
        {pending ? "Building profile… this can take a few minutes" : "Build profile with AI"}
      </button>
      {!pending && state.error && <p className="text-sm text-rose-600" role="alert">{state.error}</p>}
      {!pending && state.saved && <p className="text-sm text-emerald-600" role="status">Saved as profile version {state.saved}.</p>}
      <p className="text-xs text-slate-500">Creates a new profile version. The agent copies facts exactly and uses raw values (never &quot;alternative&quot; numbers).</p>
    </form>
  );
}
