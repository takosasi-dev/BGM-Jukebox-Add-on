// 投票で次の曲を決める。
//
// 有効にしたジュークボックス（`settings.getVotingEnabled`）では、曲を選んでも
// 即座には鳴らない。**最初の1票が入ってから `VOTE_WINDOW_TICKS` だけ受け付け**、
// 締め切ったら一番多い曲を鳴らす。同数なら抽選（テストから差し替えられるよう
// `Math.random` は注入式）。
//
// **勝者を実際に鳴らす処理は持たない。** ここで `playback.js` を直接 import すると
// 「投票 → 再生」の一方向で済む話が、`playback.js` 側にも投票の知識を持たせる
// 羽目になりかねない。代わりに `setVoteWinnerHandler` でコールバックを外から
// 差し込む（`playback.js` の `setCatalog` と同じ、依存を注入で断ち切る形）。
//
// **状態はメモリ上のみ。** 投票中にワールドを再読み込みしたら流れる、という
// 割り切り（5.2 の「ループタイマーはメモリ上のみ」と同じ位置づけ）。

import { system } from "@minecraft/server";
import { blockKey, VOTE_WINDOW_TICKS } from "./constants.js";

/** key -> { dimensionId, location, votes: Map(playerId -> {player, songId, songName}), timer, endTick } */
const rounds = new Map();

let onWinner = () => {};

/**
 * 締め切ったときに呼ぶコールバックを差し込む。
 * `(dimensionId, location, songId, voters, ranking) => void`
 *
 * **差し替える前のものを返す。** そうしないと、一度差し替えたら
 * main.js が付けた本物のハンドラへ戻す手立てが無くなる
 * （テストが個別に差し替えたあと、後続のテストで実際に鳴らなくなる）。
 */
export function setVoteWinnerHandler(fn) {
  const previous = onWinner;
  onWinner = typeof fn === "function" ? fn : () => {};
  return previous;
}

export function isVotingOpen(dimensionId, location) {
  return rounds.has(blockKey(dimensionId, location));
}

function tallyOf(round) {
  const counts = new Map();
  for (const { songId, songName } of round.votes.values()) {
    const entry = counts.get(songId) || { songId, songName, count: 0 };
    entry.count += 1;
    counts.set(songId, entry);
  }
  return [...counts.values()].sort((a, b) => b.count - a.count);
}

/** いまの得票状況。多い順。投票中でなければ空配列。 */
export function voteTally(dimensionId, location) {
  const round = rounds.get(blockKey(dimensionId, location));
  return round ? tallyOf(round) : [];
}

/** 締め切りまで残っているティック数。投票中でなければ 0。 */
export function remainingVoteTicks(dimensionId, location) {
  const round = rounds.get(blockKey(dimensionId, location));
  if (!round) return 0;
  return Math.max(0, round.endTick - system.currentTick);
}

function finishVote(key, randomFn) {
  const round = rounds.get(key);
  if (!round) return; // 途中で cancelVote された
  rounds.delete(key);
  if (round.timer !== undefined) system.clearRun(round.timer);

  const ranked = tallyOf(round);
  if (ranked.length === 0) return;
  const top = ranked[0].count;
  const winners = ranked.filter((entry) => entry.count === top);
  const winner =
    winners.length === 1 ? winners[0] : winners[Math.min(winners.length - 1, Math.floor(randomFn() * winners.length))];

  // メッセージを送るために、実際の Player オブジェクトを持ち回る
  // （id だけでは `sendMessage` できない。playback.js の `collectListeners` と同じ考え方）。
  const voters = [...round.votes.values()].map((entry) => entry.player);
  onWinner(round.dimensionId, round.location, winner.songId, voters, ranked);
}

/**
 * 投票する。**同じプレイヤーが投票し直すと、前の1票を上書きする**
 * （票を割らせない・気が変わったら選び直せるようにする）。
 *
 * @returns {{started: boolean, tally: Array}} started は「この票で投票が始まったか」
 */
export function castVote(dimensionId, location, player, song, randomFn = Math.random) {
  const key = blockKey(dimensionId, location);
  let round = rounds.get(key);
  const started = !round;
  if (!round) {
    round = {
      dimensionId,
      location,
      votes: new Map(),
      timer: undefined,
      endTick: system.currentTick + VOTE_WINDOW_TICKS,
    };
    rounds.set(key, round);
    round.timer = system.runTimeout(() => finishVote(key, randomFn), VOTE_WINDOW_TICKS);
  }
  round.votes.set(player.id, { player, songId: song.id, songName: song.displayName });
  return { started, tally: tallyOf(round) };
}

/** 投票の途中で締め切る（ブロックが壊された等）。締めていた投票の中身は捨てる。 */
export function cancelVote(dimensionId, location) {
  const key = blockKey(dimensionId, location);
  // 台が消えたのにスキップ票だけ残ると、同じ場所に置き直した台が
  // 前の票を引き継いでいきなり飛ぶ。戻り値は従来どおり「曲選びの投票があったか」。
  skipVotes.delete(key);
  const round = rounds.get(key);
  if (!round) return false;
  if (round.timer !== undefined) system.clearRun(round.timer);
  rounds.delete(key);
  return true;
}

/** プレイヤーが抜けたときの後始末。投票に残ったままにしない（結果に亡くなった人の1票が残るのは筋が悪い）。 */
export function onVoterLeft(playerId) {
  for (const round of rounds.values()) round.votes.delete(playerId);
  for (const entry of skipVotes.values()) entry.voters.delete(playerId);
}

// --- スキップ投票 ---------------------------------------------------------------
//
// 「⏭ 次の曲へ」を押した人を数えるだけの、曲選びの投票とは**別の帳簿**。
// 同じ `rounds` に相乗りさせると寿命が噛み合わない（曲選びには締め切りタイマーが
// あるが、スキップ票に締め切りは無い。人が集まるまで残す）。

/** key -> { songId, voters: Set(playerId) } */
const skipVotes = new Map();

/**
 * スキップに1票入れる。同じ人が二度押しても1票（Set なので）。
 *
 * **曲が変わったら数え直す。** 前の曲で集まりかけていた票を持ち越すと、
 * 次の曲が鳴り始めた瞬間に残り1票で飛ぶ（誰も頼んでいないのに曲が飛ぶ）。
 *
 * @returns {{have:number, need:number, passed:boolean}}
 */
export function castSkipVote(dimensionId, location, player, songId, listeners) {
  const key = blockKey(dimensionId, location);
  let entry = skipVotes.get(key);
  if (!entry || entry.songId !== songId) {
    entry = { songId, voters: new Set() };
    skipVotes.set(key, entry);
  }
  entry.voters.add(player.id);

  // `|| 0` は「聞いている人数が数えられなかった」ときの受け皿。
  // NaN のまま Math.max に渡すと need が NaN になり、何票入れても永久に通らない。
  const need = Math.max(1, Math.ceil((listeners || 0) / 2));
  const have = entry.voters.size;
  return { have, need, passed: have >= need };
}

/** スキップ票を捨てる（実際にスキップした・台が壊れた等）。 */
export function clearSkipVotes(dimensionId, location) {
  return skipVotes.delete(blockKey(dimensionId, location));
}

/** テスト用。 */
export function resetVotingState() {
  for (const round of rounds.values()) {
    if (round.timer !== undefined) system.clearRun(round.timer);
  }
  rounds.clear();
  skipVotes.clear();
}
