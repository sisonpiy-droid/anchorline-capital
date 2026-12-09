import { NextRequest, NextResponse } from "next/server";
import { loadFamilyDashboard } from "@/lib/server-data";

export const dynamic = "force-dynamic";

export async function GET(req: NextRequest) {
  const code = req.nextUrl.searchParams.get("family_code") || "FAM-01";
  const token = req.headers.get("x-family-token");
  const result = await loadFamilyDashboard(code, token);
  if (result.status !== 200) {
    return NextResponse.json({ detail: result.error }, { status: result.status });
  }
  return NextResponse.json(result.data);
}
