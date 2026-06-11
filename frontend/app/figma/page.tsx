"use client";

import dynamic from "next/dynamic";
import "./figma.css";

const MariaHK = dynamic(() => import("./components/Dashboard"), {
  ssr: false,
});

export default function Page() {
  return <MariaHK />;
}
