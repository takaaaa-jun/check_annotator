"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { apiRequest, ApiError } from "@/src/lib/api/client";

type NodeRow = { level: number; id: number; name: string; key: string; description: string };
type State = {
  revision: string; dataset: number; datasetName: string; configured: boolean;
  nodes: NodeRow[];
  paths: { id: number; keys: string[] }[];
  sources: { id: number; number: number; name: string; targets: string[] }[];
};
type Draft = {
  kind: "node" | "mapping";
  id?: number; key?: string; level?: number; name?: string; description?: string; keys: string[];
};
type Report = { changes: string[][]; confirmation: string };
const endpoint = "/api/admin/categories";
const tabs = ["カテゴリ・分類経路", "元カテゴリの対応"];
const levels = [1, 2, 3, 4, 5, 6];
const button = "min-h-11 rounded-lg border border-slate-300 px-4 py-2 text-sm font-bold hover:border-blue-500 disabled:opacity-50";
const primary = "min-h-11 rounded-lg bg-blue-700 px-5 py-2 text-sm font-bold text-white hover:bg-blue-800 disabled:opacity-50";
const field = "mt-1 block min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-base font-normal";
const message = (err: unknown) => err instanceof Error ? err.message : "操作に失敗しました。";

function Modal({ title, close, children, wide }: { title: string; close: () => void; children: React.ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const d = ref.current!; d.showModal(); return () => d.close(); }, []);
  return <dialog ref={ref} aria-label={title} onCancel={e => { e.preventDefault(); close(); }}
    className={"m-auto max-h-[94vh] overflow-auto rounded-2xl bg-white p-4 text-slate-900 shadow-xl backdrop:bg-slate-950/50 sm:p-6 " + (wide ? "w-[min(95vw,68rem)]" : "w-[min(94vw,46rem)]")}>
    <h2 className="mb-5 text-xl font-bold">{title}</h2>{children}
  </dialog>;
}

function CategoryBlocks({ nodes, selected, choose, optional = false, format }: {
  nodes: NodeRow[]; selected?: string; choose: (key: string) => void; optional?: boolean;
  format: (key: string) => string;
}) {
  const [filter, setFilter] = useState("");
  const normalize = (s: string) => s.trim().normalize("NFKC").toLowerCase();
  const options = nodes.filter(n => normalize(format(n.key)).includes(normalize(filter)));
  const block = (key: string, text: string) => <button key={key} type="button"
    aria-pressed={key === selected} onClick={() => { choose(key); setFilter(""); }}
    className={"min-h-10 max-w-full break-all rounded-lg border px-3 py-2 text-sm font-bold " +
      (key === selected ? "border-blue-700 bg-blue-700 text-white" : "border-slate-300 bg-white text-slate-800 hover:border-blue-600 hover:bg-blue-50")}>
    {text}
  </button>;
  return <div className="space-y-2">
    {nodes.length > 12 && <input type="search" aria-label="候補を絞り込む" placeholder="候補を絞り込む" className={field}
      value={filter} onChange={e => setFilter(e.target.value)} onKeyDown={e => { if (e.key === "Enter") e.preventDefault(); }} />}
    <div className="flex max-h-40 flex-wrap gap-2 overflow-y-auto p-1">
      {optional && block("", "なし")}
      {options.map(n => block(n.key, format(n.key)))}
      {!options.length && <p className="text-sm text-slate-500">該当するカテゴリはありません。</p>}
    </div>
  </div>;
}

function NamePicker({ nodes, level, choose }: {
  nodes: NodeRow[]; level: number; choose: (name: string) => void;
}) {
  const [filter, setFilter] = useState("");
  const normalize = (text: string) => text.normalize("NFKC").trim().toLowerCase();
  const results = nodes.filter(n => normalize(n.name).includes(normalize(filter)));
  return <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
    <p className="text-sm text-slate-600">名前だけをコピーします。追加先はカテゴリー{level}のままです。</p>
    <input type="search" autoFocus aria-label="既存の名称を検索" placeholder="全階層から名前を検索" value={filter}
      className={field} onChange={e => setFilter(e.target.value)} onKeyDown={e => { if (e.key === "Enter") e.preventDefault(); }} />
    <div className="max-h-48 space-y-3 overflow-y-auto p-1">
      {[level, ...levels.filter(i => i !== level)].map(i => {
        const matches = results.filter(n => n.level === i);
        return matches.length ? <section key={i}>
          <h3 className="mb-1 text-xs font-bold text-slate-600">カテゴリー{i}</h3>
          <div className="flex flex-wrap gap-2">{matches.map(n =>
            <button type="button" key={n.key} className={button + " break-all bg-white hover:bg-blue-50"}
              onClick={() => choose(n.name)}>{n.name}</button>)}</div>
        </section> : null;
      })}
      {!results.length && <p className="text-sm">該当する名称はありません。</p>}
    </div>
  </div>;
}

type Step = { key: string } | { key?: string; name: string; description: string };
type PathChange = { kind: "create_path" | "update_path"; id?: number; steps: Step[] };
type Builder = { keys: string[]; id?: number; focus?: number };

function PathBuilder({ data, initial, close, save, busy, alert }: {
  data: State; initial: Builder; close: () => void; save: (action: PathChange) => void;
  busy: boolean; alert: React.ReactNode;
}) {
  const editing = initial.id !== undefined;
  const original = initial.keys.map(k => data.nodes.find(n => n.key === k));
  const editable = (n: NodeRow) => ({ key: n.key, name: n.name, description: n.description });
  const [steps, setSteps] = useState<Step[]>(() => levels.map((_, i) =>
    initial.focus === i && original[i] ? editable(original[i]) : { key: initial.keys[i] ?? "" }));
  const [six, setSix] = useState(initial.keys.length === 6);
  const [index, setIndex] = useState(initial.focus ?? 0);
  const [copy, setCopy] = useState(false);
  const [review, setReview] = useState(false);
  const path = steps.slice(0, six ? 6 : 5);
  const current = steps[index];
  const keyOf = (step: Step) => step.key ?? "";
  const names = new Map(data.nodes.map(n => [n.key, n.name]));
  const label = (step: Step) => "name" in step ? step.name.trim() : names.get(step.key) ?? "";
  const duplicate = (step: Step, i: number) => "name" in step && data.nodes.find(n =>
    n.level === i + 1 && n.key !== step.key && n.name.toLowerCase() === label(step).toLowerCase());
  const invalid = path.findIndex((s, i) => !label(s) || duplicate(s, i));
  const others = data.paths.filter(p => p.id !== initial.id);
  const registered = others.some(p => p.keys.length === path.length && p.keys.every((k, i) => k === keyOf(path[i])));
  const removed = editing && initial.keys.slice(4).find(k => !path.some(s => s.key === k) && !others.some(p => p.keys.includes(k)));
  const unchanged = editing && path.length === initial.keys.length && path.every((s, i) =>
    s.key === initial.keys[i] && (!("name" in s) || (label(s) === original[i]?.name && s.description.trim() === original[i]?.description)));
  const shared = (key: string) => data.paths.filter(p => p.keys.includes(key)).length;
  const parent = new Map(others.filter(p => p.keys[5]).map(p => [p.keys[5], p.keys[4]]));
  const choices = data.nodes.filter(n => n.level === index + 1 &&
    (index !== 5 || !parent.has(n.key) || parent.get(n.key) === keyOf(steps[4])));
  const likely = new Set(data.paths.filter(p => p.keys.slice(0, index).every((k, i) => k === keyOf(steps[i])))
    .map(p => p.keys[index]));
  choices.sort((a,b) => Number(likely.has(b.key)) - Number(likely.has(a.key)));
  function go(i: number) { setIndex(i); setCopy(false); setReview(false); }
  function update(step: Step) {
    const next = [...steps];
    next[index] = step;
    if (index === 4 && parent.has(keyOf(next[5])) && parent.get(keyOf(next[5])) !== keyOf(step)) {
      next[5] = { key: "" };
    }
    setSteps(next);
  }
  function choose(key: string) {
    update({ key });
    if (index + 1 < path.length) go(index + 1);
  }
  const same = duplicate(current, index);
  const valid = invalid < 0 && !registered && !removed && !unchanged;
  const title = editing ? (review ? "変更内容を確認" : "カテゴリと経路を変更") : (review ? "追加する経路を確認" : "カテゴリを追加");
  return <Modal wide title={title} close={close}>
    <fieldset disabled={busy} className="min-w-0 space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-600">{editing ? "変更前 #" + initial.id + "　" + original.map(n => n?.name).join(" → ") :
          review ? "確定すると、新しいカテゴリと経路をまとめてCheckに保存します。" : "各階層を押して、既存のカテゴリを選ぶか、新しい名前を入力してください。"}</p>
        {!review && <label className="flex items-center gap-2 text-sm font-bold">
          <input className="size-4" type="checkbox" checked={six} onChange={e => {
            setSix(e.target.checked);
            if (!e.target.checked && index === 5) go(4);
            if (e.target.checked && invalid < 0) go(5);
          }} />カテゴリー6まで使う</label>}
      </div>
      <ol aria-label={editing ? "変更後の分類経路" : "追加する分類経路"} className="flex flex-col gap-1 md:flex-row md:gap-2">
        {path.map((step, i) => <li key={i} className="flex min-w-0 flex-1 flex-col items-center gap-1 md:flex-row md:gap-2">
          <button type="button" aria-current={!review && index === i ? "step" : undefined} onClick={() => go(i)}
            className={"flex w-full min-w-0 flex-1 items-center gap-2 rounded-xl border px-2 py-2 text-sm md:flex-col md:justify-center md:self-stretch md:py-4 " +
              (!review && index === i ? "border-blue-700 bg-blue-50 text-blue-900 ring-1 ring-blue-700" :
                label(step) ? "border-slate-300 bg-white hover:border-blue-500" : "border-dashed border-slate-300 bg-slate-50 text-slate-500")}>
            <span className="shrink-0 text-xs">カテゴリー{i + 1}</span>
            <strong className="break-all">{label(step) || "未選択"}</strong>
            {"name" in step && <span className="rounded bg-teal-100 px-2 text-xs text-teal-900">{step.key ? "編集" : "新規"}</span>}
          </button>
          {i < path.length - 1 && <span aria-hidden="true" className="rotate-90 text-lg leading-4 text-slate-500 md:rotate-0">→</span>}
        </li>)}
      </ol>
      {!review && <section className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-bold">カテゴリー{index + 1}{index === 5 ? "（子）" : index === 4 ? "（親）" : ""}</h3>
          <div className="flex flex-wrap gap-1 rounded-lg border border-slate-200 bg-white p-1">
            {["既存から選ぶ", "新しく作る", ...(editing && original[index] && choices.includes(original[index]) ? ["名称・説明を変更"] : [])].map((text, i) => {
              const active = i === 0 ? !("name" in current) : "name" in current && (i === 2) === !!current.key;
              return <button type="button" key={text} aria-pressed={active}
                className={"rounded-md px-3 py-2 text-sm font-bold " + (active ? "bg-blue-700 text-white" : "text-slate-700")}
                onClick={() => { if (!active) { setCopy(false); update(i === 2 ? editable(original[index]!) : i ? { name: "", description: "" } : { key: current.key ?? "" }); } }}>{text}</button>;
            })}
          </div>
        </div>
        {!("name" in current) ? <CategoryBlocks key={index} nodes={choices} selected={current.key} choose={choose} format={key => names.get(key) ?? key} /> :
          <>
            {current.key && <p className="text-sm text-amber-900">「{names.get(current.key)}」を使う全{shared(current.key)}経路の名称・説明が変わります。</p>}
            <div className="flex flex-wrap justify-between gap-2"><label htmlFor="new-path-name" className="font-bold">名称</label>
              <button type="button" className="text-sm font-bold text-blue-800" aria-expanded={copy} onClick={() => setCopy(!copy)}>{copy ? "候補を閉じる" : "既存の名称をコピー"}</button></div>
            <input id="new-path-name" autoFocus maxLength={100} className={field} value={current.name} onChange={e => update({ ...current, name: e.target.value })} />
            {copy && <NamePicker nodes={data.nodes} level={index + 1} choose={name => { update({ ...current, name }); setCopy(false); }} />}
            {same && <p className="text-sm text-amber-900">登録済みの名称です。<button type="button" className="font-bold underline" onClick={() => choose(same.key)} disabled={!choices.includes(same)}>既存の「{same.name}」を使う</button></p>}
            <label className="block text-sm">説明（任意）<textarea rows={2} className={field} maxLength={5000} value={current.description} onChange={e => update({ ...current, description: e.target.value })} /></label>
          </>}
      </section>}
      {review && path.map((s, i) => "name" in s && s.key && <p key={i} className="break-words text-sm text-amber-900">
        カテゴリー{i + 1}「{names.get(s.key)}」を使う全{shared(s.key)}経路に反映します。
        {s.description !== original[i]?.description && <> 説明を「{s.description || "なし"}」に変更します。</>}
      </p>)}
      {removed && <p className="text-sm text-amber-900">「{names.get(removed)}」を使う最後の経路です。COCOに残すため、名称・説明を変更するか、一覧から経路を複製してください。</p>}
      {registered && <p className="text-sm text-amber-900">この経路は登録済みです。階層を選んで変更してください。</p>}
      {alert}
      <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-200 pt-4">
        <button type="button" className={button + " mr-auto"} onClick={close}>キャンセル</button>
        {review ? <>
          <button type="button" className={button} onClick={() => setReview(false)}>修正する</button>
          <button type="button" className={primary} disabled={!valid || busy} onClick={() => save({ kind: editing ? "update_path" : "create_path", id: initial.id, steps: path })}>{busy ? "保存中…" : editing ? "変更を確定" : "この経路で確定"}</button>
        </> : <>
          {invalid >= 0 && invalid !== index && <button type="button" className={button} onClick={() => go(invalid)}>カテゴリー{invalid + 1}へ →</button>}
          <button type="button" className={primary} disabled={!valid} onClick={() => setReview(true)}>{editing ? "変更を確認" : "経路を確認"}</button>
        </>}
      </div>
    </fieldset>
  </Modal>;
}

export default function CategoryAdmin() {
  const [data, setData] = useState<State>();
  const [tab, setTab] = useState(0);
  const [level, setLevel] = useState(0);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState<Draft>();
  const [builder, setBuilder] = useState<Builder>();
  const [copyOpen, setCopyOpen] = useState(false);
  const nameInput = useRef<HTMLInputElement>(null);
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [unmapped, setUnmapped] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    apiRequest<State>(endpoint, { signal: controller.signal }).then(setData).catch(err => {
      if (!controller.signal.aborted) setError(message(err));
    });
    return () => controller.abort();
  }, []);

  function close() {
    if (busy) return;
    setBuilder(undefined); setDraft(undefined); setReport(undefined); setError("");
  }
  async function submit(action: Draft | PathChange | { kind: "preview" | "publish"; confirmation?: string }) {
    if (!data || busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await apiRequest<State | Report | { applied: boolean }>(endpoint, {
        method: "POST", headers: { "X-Category-Admin": "1" },
        body: JSON.stringify({ ...action, revision: data.revision }),
      });
      if ("changes" in result) setReport(result);
      else if ("applied" in result) {
        setReport(undefined); setNotice("COCOに反映しました。編集画面を再読み込みしてください。");
      } else {
        setData(result); setDraft(undefined);
        if (action.kind === "create_path" || action.kind === "update_path") {
          setBuilder(undefined); setQuery(""); setLevel(0);
          setNotice("カテゴリと分類経路をCheckに保存しました。COCOにはまだ反映していません。");
          return;
        }
        if (action.kind === "node" && !action.key && action.level) {
          setQuery("");
          if (level !== 0 || action.level < 5) setLevel(action.level);
        }
        setNotice(action.kind === "node" && !action.key
          ? "Checkに追加しました。次に「分類経路」でこのカテゴリを使う経路を登録してください。"
          : "Checkに保存しました。COCOへの反映は「差分を確認」から行えます。");
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) setReport(undefined);
      setError(message(err));
    } finally { setBusy(false); }
  }

  const alert = error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-red-800">{error} <button className="underline" onClick={() => location.reload()}>再読み込み</button></p>;
  if (!data) return <main className="mx-auto max-w-4xl space-y-6 p-8"><Link href="/admin">← 管理者画面</Link>{alert || <p>分類を読み込んでいます…</p>}</main>;
  const byKey = new Map(data.nodes.map(n => [n.key, n]));
  const label = (k: string) => byKey.get(k)?.name ?? k;
  const used = new Set(data.paths.flatMap(p => p.keys));
  const available = data.nodes.filter(n => n.level >= 5 && used.has(n.key));
  const match = (s: string) => s.normalize("NFKC").toLowerCase().includes(query.trim().normalize("NFKC").toLowerCase());
  const combined = tab === 0 && level === 0;
  const parentOf = new Map<string, string>();
  type Group = { upper: string[]; parent?: string; children: string[]; paths: State["paths"] };
  const groups = new Map<string, Group>();
  for (const path of data.paths) {
    const { keys } = path;
    const id = JSON.stringify(keys.slice(0, 5));
    const group: Group = groups.get(id) ?? { upper: keys.slice(0, 4), parent: keys[4], children: [], paths: [] };
    if (keys[5]) {
      parentOf.set(keys[5], keys[4]);
      if (!group.children.includes(keys[5])) group.children.push(keys[5]);
    }
    group.paths.push(path);
    groups.set(id, group);
  }
  for (const node of data.nodes) {
    if (node.level >= 5 && !used.has(node.key)) groups.set(node.key, {
      upper: [], parent: node.level === 5 ? node.key : undefined,
      children: node.level === 6 ? [node.key] : [], paths: [],
    });
  }
  const targetLabel = (key: string) => {
    const parent = parentOf.get(key);
    return parent ? label(parent) + " › " + label(key) : label(key);
  };
  const rows = [...groups].filter(([, g]) => {
    const keys = [...g.upper, g.parent ?? "", ...g.children];
    return match([g.upper.length ? "経路あり" : "経路未登録", ...g.paths.map(p => "#" + p.id), ...keys.flatMap(k => [k, label(k), byKey.get(k)?.description])].join(" "));
  });
  function openBuilder(next: Builder) {
    setDraft(undefined); setNotice(""); setError(""); setBuilder(next);
  }
  function nodeButton(key: string, path?: State["paths"][number]) {
    const n = byKey.get(key);
    if (!n) return label(key);
    return <button key={key} disabled={busy} aria-label={n.name + "を編集"} title={n.description || "名称と説明を編集"}
      onClick={() => path ? openBuilder({ ...path, focus: n.level - 1 }) : edit({ kind: "node", key, level: n.level, name: n.name, description: n.description, keys: [] })}
      className={"inline-flex min-h-10 max-w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-sm font-bold hover:underline " +
        (n.level === 5 ? "border-blue-200 bg-blue-50 text-blue-900" : "border-teal-200 bg-teal-50 text-teal-900")}>
      <span className="break-all">{n.name}</span>
      <svg aria-hidden="true" className="size-3.5 shrink-0 opacity-60" fill="none" stroke="currentColor" strokeWidth="1.7" viewBox="0 0 24 24"><path d="M4 16 17 3l4 4L8 20l-5 1zM14 6l4 4"/></svg>
    </button>;
  }
  const items: { title: string; sub: string; edit: Draft; tag: string }[] = tab === 0
    ? data.nodes.filter(n => n.level === level).map(n => ({
        title: targetLabel(n.key), sub: n.description || n.key, tag: used.has(n.key) ? "経路あり" : "経路未登録",
        edit: { kind: "node", key: n.key, level, name: n.name, description: n.description, keys: [] },
      }))
    : data.sources.filter(s => !unmapped || !s.targets.length).map(s => ({
        title: "#" + s.number + "　" + s.name, sub: s.targets.map(targetLabel).join(" / ") || "未設定",
        tag: s.targets.length > 1 ? "選択必須" : s.targets.length ? "対応済み" : "未対応",
        edit: { kind: "mapping", id: s.id, keys: s.targets },
      }));
  const visible = items.filter(r => match([r.title, r.sub, r.tag, r.edit.key].join(" ")));
  function edit(next: Draft) { setError(""); setNotice(""); setCopyOpen(false); setDraft(next); }
  function changeKey(index: number, value: string) {
    if (!draft) return;
    const keys = [...draft.keys]; keys[index] = value;
    setDraft({ ...draft, keys });
  }
  const source = data.sources.find(s => s.id === draft?.id);
  const nodePaths = draft?.key ? data.paths.filter(p => p.keys.includes(draft.key!)) : [];
  const existing = draft?.kind === "node" && !draft.key
    ? data.nodes.find(n => n.level === draft.level && n.name.toLowerCase() === draft.name?.trim().toLowerCase()) : undefined;
  function reuse(node: NodeRow) {
    const prefixes = data!.paths.filter(p => p.keys.includes(node.key)).map(p => p.keys.slice(0, node.level));
    const keys = Array<string>(node.level).fill("");
    keys[node.level - 1] = node.key;
    if (prefixes.length && prefixes.every(p => p.every((k, i) => k === prefixes[0][i]))) {
      openBuilder({ keys: prefixes[0] });
    } else openBuilder({ keys });
  }
  return <main className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-8">
    <Link className="text-sm font-bold text-blue-800" href="/admin">← 管理者画面</Link>
    <header className="flex flex-wrap items-center justify-between gap-4">
      <div><h1 className="text-3xl font-extrabold">カテゴリ管理</h1>
        <p className="mt-2 text-sm text-slate-600">Checkで保存した変更をまとめて確認し、COCOに反映します。</p></div>
      <div className="flex items-center gap-3"><span className="text-sm">{data.datasetName} {data.dataset ? "#" + data.dataset : ""}</span>
        <button disabled={busy || !data.configured} className={primary} onClick={() => submit({ kind: "preview" })}>COCOとの差分を確認</button></div>
    </header>
    {!data.configured && <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">COCO連携の初期設定が必要です。Checkへの保存は可能です。</p>}
    {notice && <p role="status" className="rounded-lg bg-emerald-50 p-3 text-emerald-900">{notice}</p>}
    {!draft && !report && !builder && alert}
    <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      <nav aria-label="管理対象" className="flex flex-wrap gap-4 border-b border-slate-200 px-5">
        {tabs.map((t, i) => <button key={t} aria-pressed={i === tab} onClick={() => { setTab(i); setQuery(""); }}
          className={"border-b-2 py-4 text-sm font-bold " + (i === tab ? "border-blue-700 text-blue-700" : "border-transparent text-slate-600")}>{t}　{i === 0 ? data.nodes.length + "件・" + data.paths.length + "経路" : data.sources.length}</button>)}
      </nav>
      <div className="space-y-4 bg-slate-50 p-5">
        <p className="text-sm text-slate-600">{[
          combined ? "「変更」で経路や名称を編集できます。「複製」で今の経路を使って新しく追加できます。" : "第1〜4階層は分類用です。第5・6階層は経路に登録するとCOCOの候補になります。",
          "元カテゴリごとに置換先を指定します。複数ある場合は、矩形ごとに選択が必要です。",
        ][tab]}</p>
        <div className="flex flex-wrap items-center gap-3">
          {tab === 0 && <select aria-label="階層" className={button + " bg-white"} value={level} onChange={e => { setLevel(+e.target.value); setQuery(""); }}>
            <option value={0}>カテゴリー 5・6（親子）</option>
            {levels.map(i => <option key={i} value={i}>カテゴリー {i}</option>)}</select>}
          <input type="search" className={button + " min-w-0 flex-1 bg-white"} placeholder="名称・番号で検索" aria-label="検索" value={query} onChange={e => setQuery(e.target.value)} />
          <span className="text-sm text-slate-600">{combined ? rows.length + " 行" : visible.length + " 件"}</span>
          {tab === 1 ? <label className="text-sm"><input type="checkbox" checked={unmapped} onChange={e => setUnmapped(e.target.checked)} /> 未対応のみ</label>
            : <button disabled={busy} className={primary} onClick={() => openBuilder({ keys: [] })}>＋ カテゴリを追加</button>}
          {tab === 0 && level !== 0 && <button disabled={busy} className={button} onClick={() => edit({ kind: "node", level, keys: [] })}>経路なしで単独登録</button>}
        </div>
      </div>
      {combined && <div className="hidden grid-cols-[3fr_2fr_5fr] gap-4 border-y border-slate-200 px-5 py-3 text-sm font-bold md:grid">
        <span>上位経路（1 → 4）</span><span className="text-blue-900">カテゴリー5（親）</span>
        <div className="flex justify-between"><span className="text-teal-900">カテゴリー6（子）</span><span>経路の操作</span></div>
      </div>}
      {combined ? <ul className="divide-y divide-slate-200">{rows.map(([id, g]) =>
        <li key={id} className="grid items-center gap-3 px-5 py-2 hover:bg-slate-50 md:grid-cols-[3fr_2fr_5fr] md:gap-4">
          <div className="break-words text-sm leading-6 text-slate-600">{g.upper.length ? g.upper.map(label).join(" › ") : <span className="font-bold text-amber-800">経路未登録</span>}</div>
          <div><span className="mr-2 text-sm font-bold md:hidden">カテゴリー5</span>{g.parent ? nodeButton(g.parent, g.paths[0]) : "未設定"}</div>
          <div className="divide-y divide-slate-100">
            {!g.paths.length && (g.children.length ? nodeButton(g.children[0]) : "—")}
            {g.paths.map(p => <div key={p.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <div className="min-w-0 flex-auto md:flex-1">
                {p.keys[5] ? nodeButton(p.keys[5], p) : <span className="text-sm text-slate-500">カテゴリー5まで</span>}
              </div>
              <div className="flex items-center gap-2">
                <span className="text-xs text-slate-500">#{p.id}</span>
                <button disabled={busy} className={button + " bg-white text-blue-800"} aria-label={`経路 #${p.id} を変更`} onClick={() => openBuilder(p)}>変更</button>
                <button disabled={busy} className={button + " bg-white"} aria-label={`経路 #${p.id} を複製`} onClick={() => openBuilder({ keys: p.keys })}>複製</button>
              </div>
            </div>)}
          </div>
        </li>)}</ul> : <ul className="divide-y divide-slate-100">{visible.map(({ title, sub, tag, edit: item }) =>
        <li key={item.key || item.id} className="flex flex-wrap items-center gap-3 px-5 py-4">
          <div className="min-w-48 flex-1 break-words"><h2 className="font-bold">{title}</h2><p className="mt-1 text-sm text-slate-600">{sub}</p></div>
          <span className="rounded-md bg-slate-100 px-2 py-1 text-xs font-bold text-slate-700">{tag}</span>
          <button disabled={busy} className={button + " text-blue-800"} aria-label={title + "を編集"} onClick={() => edit(item)}>編集</button>
        </li>)}</ul>}
      {!(combined ? rows : visible).length && <p className="p-10 text-center text-slate-500">該当する項目はありません。</p>}
    </section>
    {builder && <PathBuilder initial={builder} data={data} busy={busy} close={close} save={submit} alert={alert} />}
    {draft && <Modal title={draft.kind === "node" ? (draft.key ? "カテゴリー " + draft.level + " を編集" : "経路なしで単独登録") : "#" + source?.number + " " + source?.name + " の対応"} close={close}>
      <form onSubmit={e => { e.preventDefault(); if (!existing) void submit({ ...draft, keys: draft.keys.filter(Boolean) }); }}>
        <fieldset disabled={busy} className="space-y-4">
          {draft.kind === "node" && <>
            {!draft.key && <fieldset>
              <legend className="mb-2 font-bold">追加先の階層</legend>
              <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">{levels.map(i =>
                <label key={i} className="cursor-pointer">
                  <input className="peer sr-only" name="level" type="radio" value={i} checked={draft.level === i}
                    onChange={() => { setDraft({ ...draft, level: i }); setCopyOpen(false); }} />
                  <span className="flex min-h-11 items-center justify-center rounded-lg border border-slate-300 text-sm font-bold hover:border-blue-600 peer-checked:border-blue-700 peer-checked:bg-blue-700 peer-checked:text-white peer-focus-visible:ring-2 peer-focus-visible:ring-blue-400 peer-focus-visible:ring-offset-2">カテゴリー{i}</span>
                </label>)}</div>
              <p className="mt-2 text-sm text-slate-600">{draft.level === 6 ? "カテゴリー6は子カテゴリです。保存後に分類経路で親のカテゴリー5を指定します。" :
                draft.level === 5 ? "カテゴリー5は親カテゴリです。分類経路でカテゴリー6を紐づけられます。" :
                "カテゴリー1〜4は、分類経路で使う上位カテゴリです。"}</p>
            </fieldset>}
            {!!nodePaths.length && <details open={nodePaths.length <= 3} className="rounded-lg bg-slate-50 p-3 text-sm text-slate-700">
              <summary className="cursor-pointer font-bold">このカテゴリを使う経路（{nodePaths.length}件）</summary>
              <ul className="mt-2 max-h-40 space-y-2 overflow-auto">{nodePaths.map(p => <li key={p.id}>{p.keys.map(label).join(" › ")}</li>)}</ul>
            </details>}
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label htmlFor="category-name" className="font-bold">名称</label>
                {!draft.key && <button type="button" aria-expanded={copyOpen} className="py-2 text-sm font-bold text-blue-700 hover:underline"
                  onClick={() => setCopyOpen(!copyOpen)}>{copyOpen ? "候補を閉じる" : "既存の名称をコピー"}</button>}
              </div>
              <input id="category-name" ref={nameInput} autoFocus required maxLength={100} placeholder="新しいカテゴリ名を入力" className={field}
                value={draft.name ?? ""} onChange={e => setDraft({ ...draft, name: e.target.value })} />
            </div>
            {!draft.key && copyOpen && <NamePicker nodes={data.nodes} level={draft.level!} choose={name => {
              setDraft({ ...draft, name }); setCopyOpen(false); nameInput.current?.focus();
            }} />}
            {existing && <div className="space-y-2 rounded-lg bg-blue-50 p-3 text-sm text-blue-900">
              <p>この階層に同じ名称があります。新しく追加する場合は名称を変更してください。</p>
              <button type="button" className={button + " bg-white"} onClick={() => reuse(existing)}>このカテゴリで経路を追加</button>
            </div>}
            <label className="block font-bold">説明 <span className="text-sm font-normal text-slate-500">（任意）</span><textarea rows={draft.key ? 4 : 2} maxLength={5000} className={field} value={draft.description ?? ""} onChange={e => setDraft({ ...draft, description: e.target.value })} /></label>
            {draft.key && <p className="text-sm">改名すると既存の表示も変わります。</p>}
          </>}
          {draft.kind === "mapping" && <>
            <p className="text-sm">先頭が代表対応です。すべて外して保存すると未対応になります。保存済みの矩形は変更しません。</p>
            {draft.keys.map((key, index) => <div className="flex items-center gap-2" key={index}>
              <select className={field} required aria-label={"候補 " + (index + 1)} value={key} onChange={e => changeKey(index, e.target.value)}>
                <option value="">候補を選択</option>{available.map(n => <option key={n.key} value={n.key} disabled={key !== n.key && draft.keys.includes(n.key)}>第{n.level}階層　{targetLabel(n.key)}</option>)}
              </select>
              <button type="button" className={button + " shrink-0"} onClick={() => setDraft({ ...draft, keys: draft.keys.filter((_, i) => i !== index) })}>外す</button>
            </div>)}
            <button type="button" className={button} onClick={() => setDraft({ ...draft, keys: [...draft.keys, ""] })}>＋ 候補を追加</button>
          </>}
          <div className="flex flex-wrap justify-end gap-3 border-t border-slate-200 pt-4"><button type="button" className={button} onClick={close}>キャンセル</button><button disabled={!!existing || (draft.kind === "node" && !draft.name?.trim())} className={primary}>{draft.kind === "node" && !draft.key ? "カテゴリー" + draft.level + "に追加" : "Checkに保存"}</button></div>
        </fieldset>
      </form>{alert}
    </Modal>}
    {report && <Modal title={"COCOへの変更　" + report.changes.length + " 件"} close={close}>
      <p className="text-sm">{report.changes.length ? "全管理者の保存済み変更を反映します。既存の矩形のカテゴリIDや座標は変更しません。" : "反映する差分はありません。"}</p>
      <ul className="my-4 max-h-[50vh] divide-y divide-slate-200 overflow-auto">{report.changes.map(([kind, key, before, after], i) =>
        <li key={i} className="break-words py-3 text-sm"><b>{kind}　{key}</b><p className="whitespace-pre-wrap text-slate-600">{before || "なし"} → <span className="font-bold text-blue-800">{after || "なし"}</span></p></li>)}</ul>
      {alert}<div className="flex justify-end gap-3"><button disabled={busy} className={button} onClick={close}>閉じる</button>
        {!!report.changes.length && <button className={primary} disabled={busy} onClick={() => submit({ kind: "publish", confirmation: report.confirmation })}>{busy ? "反映中…" : "確認してCOCOに反映"}</button>}</div>
    </Modal>}
  </main>;
}
