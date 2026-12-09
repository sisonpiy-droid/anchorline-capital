import { NextResponse } from "next/server";
import { loadKarthikDashboard } from "@/lib/server-data";

export const dynamic = "force-dynamic";

export async function GET() {
  const data = await loadKarthikDashboard();
  return NextResponse.json(data);
}
