import { NextRequest, NextResponse } from "next/server";
import { loadTradeDossier } from "@/lib/server-data";

export const dynamic = "force-dynamic";

export async function GET(
  _req: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const { id } = await context.params;
  const dossier = await loadTradeDossier(id);
  if (!dossier) {
    return NextResponse.json({ detail: "Trade dossier not found." }, { status: 404 });
  }
  return NextResponse.json(dossier);
}
