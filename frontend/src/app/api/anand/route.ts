import { NextResponse } from "next/server";
import { loadAnandDashboard } from "@/lib/server-data";

export const dynamic = "force-dynamic";

export async function GET() {
  const data = await loadAnandDashboard();
  return NextResponse.json(data);
}
