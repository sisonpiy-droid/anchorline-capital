"use client";

import React, { useCallback, useEffect, useState } from "react";
import type {
  AnandDashboardData,
  FamilyDashboardData,
  HealthData,
  KarthikDashboardData,
} from "@/lib/types";
import { AnandView } from "./AnandView";
import { AppShell, type AudienceRole } from "./AppShell";
import { FamilyView } from "./FamilyView";
import { KarthikView } from "./KarthikView";

interface DashboardHubProps {
  initialRole: AudienceRole;
  initialHealth: HealthData;
  initialKarthik: KarthikDashboardData;
  initialAnand: AnandDashboardData;
  initialFamily: FamilyDashboardData;
}

export function DashboardHub({
  initialRole,
  initialHealth,
  initialKarthik,
  initialAnand,
  initialFamily,
}: DashboardHubProps) {
  const [role, setRole] = useState<AudienceRole>(initialRole);
  const [health, setHealth] = useState<HealthData>(initialHealth);
  const [karthik, setKarthik] = useState<KarthikDashboardData>(initialKarthik);
  const [anand, setAnand] = useState<AnandDashboardData>(initialAnand);
  const [family, setFamily] = useState<FamilyDashboardData>(initialFamily);
  const [refreshing, setRefreshing] = useState(false);

  const refreshAll = useCallback(async () => {
    setRefreshing(true);
    try {
      const [h, k, a, f] = await Promise.all([
        fetch("/api/health", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)),
        fetch("/api/karthik", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)),
        fetch("/api/anand", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)),
        fetch("/api/family?family_code=FAM-01", { cache: "no-store" }).then((r) =>
          r.ok ? r.json() : null
        ),
      ]);
      if (h) setHealth(h as HealthData);
      if (k) setKarthik(k as KarthikDashboardData);
      if (a) setAnand(a as AnandDashboardData);
      if (f) setFamily(f as FamilyDashboardData);
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    const id = setInterval(() => {
      void refreshAll();
    }, 30_000);
    return () => clearInterval(id);
  }, [refreshAll]);

  const dataSource =
    role === "karthik"
      ? karthik.portfolio.data_source
      : role === "anand"
        ? anand.summary.data_source
        : family.summary.data_source;

  return (
    <AppShell
      activeRole={role}
      onRoleChange={setRole}
      health={health}
      dataSource={dataSource}
      onRefresh={() => void refreshAll()}
      refreshing={refreshing}
    >
      {role === "karthik" && <KarthikView data={karthik} />}
      {role === "family" && <FamilyView initialData={family} />}
      {role === "anand" && <AnandView data={anand} />}
    </AppShell>
  );
}
