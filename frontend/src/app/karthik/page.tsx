import React from "react";
import { DashboardHub } from "@/components/DashboardHub";
import {
  loadAnandDashboard,
  loadFamilyDashboard,
  loadHealth,
  loadKarthikDashboard,
} from "@/lib/server-data";

export const dynamic = "force-dynamic";

export default async function KarthikPage() {
  const [health, karthik, anand, familyRes] = await Promise.all([
    loadHealth(),
    loadKarthikDashboard(),
    loadAnandDashboard(),
    loadFamilyDashboard("FAM-01"),
  ]);
  return (
    <DashboardHub
      initialRole="karthik"
      initialHealth={health}
      initialKarthik={karthik}
      initialAnand={anand}
      initialFamily={familyRes.data!}
    />
  );
}
