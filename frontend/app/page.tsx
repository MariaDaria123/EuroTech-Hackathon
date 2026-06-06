"use client";

import dynamic from "next/dynamic";
import "./figma/figma.css";

const MariaHK = dynamic(() => import("./figma/components/Dashboard"), {
  ssr: false,
});

export default function Home() {
  return <MariaHK />;
}
