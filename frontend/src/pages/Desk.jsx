import React from "react";
import Worklist from "./Worklist";
import { WORKLISTS } from "../config/worklists";

// <Desk kind="invoice" />   <Desk kind="credit_note" />
export default function Desk({ userId, showToast, kind = "invoice" }) {
  const config = WORKLISTS[kind];
  if (!config) return <p style={{ padding: "1rem" }}>Unknown list type: {kind}</p>;
  // key makes React reset search/filter state when kind changes
  return <Worklist key={kind} config={config} userId={userId} showToast={showToast} />;
}