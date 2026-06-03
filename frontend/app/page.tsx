async function getRisk() {
  const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL}/risk`, {
    cache: "no-store",
  });

  if (!res.ok) {
    throw new Error("Failed to fetch risk data");
  }

  return res.json();
}

export default async function Home() {
  const risk = await getRisk();

  return (
    <main className="min-h-screen bg-slate-100 p-8">
      <div className="mx-auto max-w-3xl rounded-xl bg-white p-6 shadow">
        <h1 className="text-3xl font-bold">
          EuroTech Health Risk Dashboard
        </h1>

        <div className="mt-6 rounded-lg border p-4">
          <p className="text-sm text-gray-500">Current risk level</p>
          <p className="mt-2 text-2xl font-semibold">{risk.risk_level}</p>
          <p className="mt-1 text-gray-700">Score: {risk.score}</p>
        </div>

        <div className="mt-6 rounded-lg border p-4">
          <p className="font-semibold">Summary</p>
          <p className="mt-2 text-gray-700">{risk.summary}</p>
        </div>

        <div className="mt-6 rounded-lg border p-4">
          <p className="font-semibold">Reasons</p>
          <ul className="mt-2 list-disc pl-5 text-gray-700">
            {risk.reasons.map((reason: string) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </div>
      </div>
    </main>
  );
}