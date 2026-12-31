// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import CategoryAdmin from "./page";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it.each([5, 6])("カテゴリー1から%dまで選び、確認後に経路を一括保存する", async count => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  const nodes = ["食品", "主食", "ご飯物", "丼物"].map((name, i) =>
    ({ name, key: String(i), level: i + 1, description: "" }));
  const state = { nodes, paths: [], sources: [], revision: "old" };
  const sent: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => {
    if (init.body) sent.push(JSON.parse(init.body));
    return Response.json(state);
  }));
  const user = userEvent.setup();
  render(<CategoryAdmin />);
  await user.click(await screen.findByText(/カテゴリを追加/));
  const modal = within(screen.getByRole("dialog"));
  expect(modal.getByText("経路を確認")).toBeDisabled();
  for (const { name } of nodes) await user.click(modal.getByRole("button", { name }));
  await user.click(modal.getByText("新しく作る"));
  await user.type(modal.getByLabelText("名称"), "カツ丼");
  if (count === 6) {
    await user.click(modal.getByLabelText("カテゴリー6まで使う"));
    await user.click(modal.getByText("新しく作る"));
    await user.type(modal.getByLabelText("名称"), "豚カツ丼");
  }
  expect(modal.getAllByText("→")).toHaveLength(count - 1);
  await user.click(modal.getByText("経路を確認"));
  await user.click(modal.getByText("修正する"));
  expect(modal.getByLabelText("名称")).toHaveValue(count === 6 ? "豚カツ丼" : "カツ丼");
  await user.click(modal.getByText("経路を確認"));
  expect(sent).toHaveLength(0);
  await user.click(modal.getByText("この経路で確定"));
  expect(sent).toEqual([{ kind: "create_path", revision: "old", steps: [
    ...nodes.map(n => ({ key: n.key })), { name: "カツ丼", description: "" },
    ...(count === 6 ? [{ name: "豚カツ丼", description: "" }] : []),
  ] }]);
});

it("ブロックから別階層の名称をコピーし、同階層の既存カテゴリは経路に再利用する", async () => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  const nodes = ["食品", "穀物", "小麦", "パン類", "パン", "食パン"].map((name, i) =>
    ({ name, key: String(i), level: i + 1, description: "" }));
  const keys = ["0", "1", "2", "3", "4"];
  const state = { nodes, paths: [{ id: 1, keys }], sources: [], revision: "original" };
  const sent: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => {
    if (init.body) sent.push(JSON.parse(init.body));
    return Response.json(state);
  }));
  const user = userEvent.setup();
  render(<CategoryAdmin />);
  await user.selectOptions(await screen.findByLabelText("階層"), "5");
  await user.click(screen.getByText("経路なしで単独登録"));
  const modal = within(screen.getByRole("dialog"));
  expect(modal.queryByRole("searchbox")).not.toBeInTheDocument();
  await user.click(modal.getByText("既存の名称をコピー"));
  await user.type(modal.getByRole("searchbox"), "パン類");
  expect(modal.queryByText("パン")).not.toBeInTheDocument();
  await user.click(modal.getByText("パン類"));
  expect(modal.getByLabelText("名称")).toHaveValue("パン類");
  expect(modal.getByRole("radio", { name: "カテゴリー5" })).toBeChecked();
  expect(modal.queryByRole("searchbox")).not.toBeInTheDocument();
  await user.click(modal.getByText("既存の名称をコピー"));
  await user.click(modal.getByText("パン"));
  expect(modal.getByText("カテゴリー5に追加")).toBeDisabled();
  await user.click(modal.getByText("このカテゴリで経路を追加"));
  const builder = within(screen.getByRole("dialog"));
  expect(builder.getByRole("list")).toHaveTextContent("パン類");
  expect(builder.getByText("経路を確認")).toBeDisabled();
  await user.click(builder.getByLabelText("カテゴリー6まで使う"));
  await user.click(builder.getByText("食パン"));
  await user.click(builder.getByText("経路を確認"));
  expect(sent).toHaveLength(0);
  await user.click(builder.getByText("この経路で確定"));
  expect(sent).toMatchObject([{ kind: "create_path", steps: [...keys, "5"].map(key => ({ key })) }]);
});

it.each([1, 2, 3, 4, 5, 6])("カテゴリー%dを単独登録し、保存した項目を表示する", async level => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  const state = { revision: "old", nodes: [], paths: [], sources: [], datasetName: "food" };
  const sent: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => {
    if (!init.body) return Response.json(state);
    const action = JSON.parse(init.body);
    sent.push(action);
    return Response.json({ ...state, nodes: [{ ...action, key: level + ":new" }] });
  }));
  const user = userEvent.setup();
  render(<CategoryAdmin />);
  await user.selectOptions(await screen.findByLabelText("階層"), "5");
  await user.type(screen.getByLabelText("検索"), "以前の検索");
  await user.click(screen.getByText("経路なしで単独登録"));
  await user.click(screen.getByRole("radio", { name: "カテゴリー" + level }));
  expect(screen.getByText("カテゴリー" + level + "に追加")).toBeDisabled();
  await user.type(screen.getByLabelText("名称"), "新しい分類");
  await user.click(screen.getByText("カテゴリー" + level + "に追加"));
  expect(await screen.findByText("新しい分類")).toBeInTheDocument();
  expect(sent).toMatchObject([{ kind: "node", level, name: "新しい分類" }]);
  expect(screen.getByLabelText("階層")).toHaveValue(String(level));
});

it("子の検索で上位経路と兄弟を残し、正しい階層を編集できる", async () => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  const names = ["食品", "穀物", "小麦", "パン類", "パン", "食パン", "クロワッサン", "未登録の子"];
  const nodes = names.map((name, i) => ({ name, key: String(i), level: Math.min(i + 1, 6), description: "" }));
  const paths = [["0","1","2","3","4"], ["0","1","2","3","4","5"], ["0","1","2","3","4","6"]].map((keys, id) => ({ id: id + 1, keys }));
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ nodes, paths, sources: [{ id: 1, number: 96, name: "パン系", targets: ["6"] }] })));
  const user = userEvent.setup();
  render(<CategoryAdmin />);
  expect(await screen.findByText("未登録の子")).toBeInTheDocument();
  await user.type(screen.getByLabelText("検索"), "クロワッサン");
  expect(screen.queryByText("未登録の子")).not.toBeInTheDocument();
  expect(screen.getByText("食品 › 穀物 › 小麦 › パン類")).toBeInTheDocument();
  expect(screen.getByText("カテゴリー5まで")).toBeInTheDocument();
  expect(screen.getByText("食パン")).toBeInTheDocument();
  await user.click(screen.getByText("クロワッサン"));
  expect(screen.getByRole("dialog", { name: "カテゴリと経路を変更" })).toBeInTheDocument();
  expect(screen.getByLabelText("名称")).toHaveValue("クロワッサン");
  await user.click(screen.getByText("キャンセル"));
  await user.click(screen.getByText(/元カテゴリの対応/));
  expect(screen.getByText("パン › クロワッサン")).toBeInTheDocument();
});

it("統合一覧で選んだ経路だけを変更し、複製は新規経路として開く", async () => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  const nodes = ["食品", "主食", "小麦", "パン類", "パン", "食パン"].map((name, i) =>
    ({ name, key: String(i), level: i + 1, description: "" }));
  const keys = nodes.map(n => n.key);
  const state = { nodes, paths: [{ id: 7, keys }, { id: 8, keys: keys.slice(0, 5) }], sources: [], revision: "old" };
  const sent: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => {
    if (init.body) sent.push(JSON.parse(init.body));
    return Response.json(state);
  }));
  const user = userEvent.setup();
  render(<CategoryAdmin />);
  await user.click(await screen.findByRole("button", { name: "経路 #7 を複製" }));
  expect(screen.getByRole("dialog", { name: "カテゴリを追加" })).toBeInTheDocument();
  await user.click(screen.getByText("キャンセル"));
  await user.click(screen.getByRole("button", { name: "経路 #7 を変更" }));
  const modal = within(screen.getByRole("dialog"));
  expect(modal.getByText("変更を確認")).toBeDisabled();
  await user.click(modal.getByText("小麦"));
  await user.click(modal.getByText("名称・説明を変更"));
  expect(modal.getByText(/全2経路/)).toBeInTheDocument();
  await user.type(modal.getByLabelText("名称"), "粉");
  await user.click(modal.getByText("変更を確認"));
  expect(sent).toHaveLength(0);
  await user.click(modal.getByText("変更を確定"));
  expect(sent).toEqual([{ kind: "update_path", id: 7, revision: "old",
    steps: keys.map(key => key === "2" ? { key, name: "小麦粉", description: "" } : { key }) }]);
});

it("Check保存とCOCO反映を分離し、確認した差分だけを送る", async () => {
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  const state = { revision: "old", nodes: [], paths: [], sources: [], configured: true, dataset: 2, datasetName: "food" };
  const sent: Record<string, string>[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => {
    if (!init.body) return Response.json(state);
    const action = JSON.parse(init.body);
    sent.push(action);
    if (action.kind === "node") return Response.json({ ...state, revision: "new" });
    if (action.kind === "preview") return Response.json({ confirmation: "verified", changes: [["名称", "5:key", "旧", "新"]] });
    return Response.json({ applied: true });
  }));
  const user = userEvent.setup();
  render(<CategoryAdmin />);
  await user.selectOptions(await screen.findByLabelText("階層"), "5");
  await user.click(screen.getByText("経路なしで単独登録"));
  await user.type(screen.getByLabelText("名称"), "新");
  await user.click(screen.getByText("カテゴリー5に追加"));
  expect(sent).toHaveLength(1);
  expect(sent[0]).toMatchObject({ kind: "node", level: 5, name: "新" });
  await user.click(screen.getByText("COCOとの差分を確認"));
  expect(sent[1]).toEqual({ kind: "preview", revision: "new" });
  await user.click(await screen.findByText("確認してCOCOに反映"));
  expect(sent[2]).toEqual({ kind: "publish", confirmation: "verified", revision: "new" });
  expect(await screen.findByRole("status")).toHaveTextContent("COCOに反映しました");
});
