import { NextResponse } from "next/server";
import { loadHealth } from "@/lib/server-data";

export const dynamic = "force-dynamic";

export async function GET() {
  const data = await loadHealth();
  return NextResponse.json(data);
}
