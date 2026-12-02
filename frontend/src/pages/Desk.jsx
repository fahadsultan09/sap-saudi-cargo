import React from "react";
import Worklist from "./Worklist";
import { WORKLISTS } from "../config/worklists";

export default function Desk({ session, showToast, kind = "invoice" }) {
  const worklistConfig = WORKLISTS[kind];
  if (!worklistConfig) return <p style={{ padding: "1rem" }}>Unknown list type: {kind}</p>;
  return <Worklist key={kind} config={worklistConfig} session={session} showToast={showToast} />;
}
