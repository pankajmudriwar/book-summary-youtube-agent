"use client";

import { useState } from "react";
import { ArrowRight, RefreshCw } from "lucide-react";
import type { Book } from "@/lib/types";

const lessons = [
  ["बचत", "रोजचे ₹२० वाचवले तर वर्षभरात किती जमतील?"],
  ["बजेट", "₹५०० पॉकेटमनी महिनाभर कसा पुरवायचा?"],
  ["महागाई", "पूर्वी ₹१० मध्ये दोन वडे मिळायचे, आता एकच का?"],
  ["सुरक्षा", "पैसे घ्यायला UPI पिन टाकावा लागतो का?"],
  ["व्याज", "चक्रवाढ व्याजात व्याजावर व्याज कसं मिळतं?"],
  ["कर्ज", "मोबाईलचा छोटा हप्ता खिशाला महाग कसा पडतो?"],
  ["बचत", "अचानक सायकल बिघडली तर पैसे कुठून आणायचे?"],
  ["बजेट", "बसचा पास की रोजचं तिकीट — काय स्वस्त पडेल?"],
  ["महागाई", "बचत वाढली तरी खरेदीची ताकद कमी कशी होते?"],
  ["सुरक्षा", "फुकटच्या बक्षिसासाठी आधी पैसे का मागतात?"],
  ["व्याज", "साधं व्याज आणि चक्रवाढ व्याज यात फरक काय?"],
  ["कर्ज", "क्रेडिट कार्डचं फक्त किमान बिल भरलं तर काय होतं?"],
  ["गुंतवणूक", "कंपनीचा एक शेअर घेतला म्हणजे काय घेतलं?"],
  ["जोखीम", "सगळे पैसे एकाच ठिकाणी ठेवणं धोक्याचं का?"],
  ["बँक", "बँक तुमच्या ठेवीवर व्याज कसं देते?"],
  ["गुंतवणूक", "म्युच्युअल फंडात अनेकांचे पैसे एकत्र का करतात?"],
  ["जोखीम", "विमा घेतल्यावर प्रत्येक खर्च परत मिळतो का?"],
  ["बँक", "मुदत ठेव आणि आवर्ती ठेव कशा वेगळ्या आहेत?"],
  ["गुंतवणूक", "एसआयपी म्हणजे नक्की काय आणि परतावा ठरलेला असतो का?"],
  ["बजेट", "५० टक्के सूट म्हणजे खरंच बचत झाली का?"],
];

export type Idea = { topic: string; format: "9:16" | "16:9" };

export default function FinanceIdeas({ books, busy, run, privacy }: {
  books: Book[]; busy: boolean; run: (idea: Idea) => void; privacy?: string;
}) {
  const [format, setFormat] = useState<Idea["format"]>("9:16");
  const [offset, setOffset] = useState(0);
  const [custom, setCustom] = useState("");
  const used = new Set(books.map(b => b.book_title.trim()));
  const last = lessons.find(([, title]) => title === books[0]?.book_title)?.[0];
  const followUps = books.flatMap(b => b.next_topics ?? [])
    .map(title => ["पुढचा प्रश्न", title]);
  const starters = [...lessons]
    .sort(([a], [b]) => Number(b === last) - Number(a === last));
  const remaining = [...followUps, ...starters].filter(([, title]) => {
    if (used.has(title)) return false;
    used.add(title);
    return true;
  });
  const visible = remaining.length ? [...remaining, ...remaining]
    .slice(offset % remaining.length, offset % remaining.length + Math.min(3, remaining.length)) : [];
  return (
    <section className="rounded-3xl border border-emerald-300/20 bg-gradient-to-br from-emerald-950/60 to-zinc-950 p-5 md:p-7 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-white" lang="mr">पुढचा विषय कोणता?</h2>
          <p className="text-xs text-zinc-400 mt-1">Ideas based on your queue · YouTube visibility: {privacy ?? "Check settings"}</p>
        </div>
        <div className="flex gap-1 bg-black/40 p-1 rounded-xl">
          {(["9:16", "16:9"] as const).map(f =>
            <button key={f} aria-pressed={f === format} onClick={() => setFormat(f)}
              className={`rounded-lg px-3 py-2 text-xs font-semibold ${format === f ? "bg-emerald-300 text-emerald-950" : "text-zinc-300"}`}>
              {f === "9:16" ? "Short · 9:16" : "Full video · 16:9"}
            </button>)}
        </div>
      </div>
      <div className="grid md:grid-cols-3 gap-3">
        {visible.map(([category, topic]) =>
          <article key={topic} className="flex flex-col rounded-2xl bg-black/30 border border-white/10 p-4">
            <span className="text-emerald-300 text-sm" lang="mr">{category}</span>
            <h3 className="text-lg leading-relaxed text-white my-3 flex-1" lang="mr">{topic}</h3>
            <button disabled={busy} onClick={() => run({topic, format})}
              className="flex items-center justify-between text-sm font-semibold text-emerald-200 hover:text-white disabled:opacity-40">
              Generate &amp; upload <ArrowRight size={16}/>
            </button>
          </article>)}
      </div>
      <form className="flex flex-wrap gap-3 items-center" onSubmit={e => {
        e.preventDefault();
        if (!busy && custom.trim()) run({topic: custom.trim(), format});
      }}>
        {remaining.length > 3 && <button type="button" onClick={() => setOffset(offset + 3)}
          className="flex gap-2 items-center text-sm text-zinc-300"><RefreshCw size={14}/> More ideas</button>}
        <input aria-label="Custom finance topic" maxLength={180} value={custom} onChange={e => setCustom(e.target.value)}
          className="min-w-0 w-full sm:w-auto flex-auto rounded-xl bg-black/30 border border-white/15 p-3 text-white text-sm"
          placeholder="Or enter your own finance topic"/>
        <button disabled={busy || !custom.trim()} className="rounded-xl bg-emerald-300 text-emerald-950 px-4 py-3 text-sm font-semibold disabled:opacity-40">Generate &amp; upload</button>
      </form>
      {busy && <p role="status" className="text-sm text-emerald-200">Production in progress. Follow the stages below.</p>}
    </section>
  );
}
