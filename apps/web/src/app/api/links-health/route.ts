import { API_URL, TOKEN } from "@/lib/api";

// CSV export of the link-apply health table; the token never reaches the browser.
export async function GET(req: Request) {
  const days = new URL(req.url).searchParams.get("days") ?? "30";
  const res = await fetch(`${API_URL}/api/v1/links/health?format=csv&days=${encodeURIComponent(days)}`, {
    headers: { Authorization: `Bearer ${TOKEN}` }, cache: "no-store",
  });
  return new Response(res.body, {
    status: res.status,
    headers: {
      "Content-Type": res.headers.get("Content-Type") ?? "text/csv",
      "Content-Disposition": res.headers.get("Content-Disposition") ?? 'attachment; filename="link-apply-health.csv"',
    },
  });
}
