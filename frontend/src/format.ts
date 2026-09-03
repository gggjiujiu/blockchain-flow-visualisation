// Turning the raw values into what the picture shows.
//
// An amount is held as a whole number of millionths of the chain's
// smallest unit, in a BigInt. Two things force that shape. A token with
// 18 decimals runs past what a JavaScript number holds exactly, so the
// last digits of an ordinary transfer would be noise; and a share of a
// band can be a fraction of a smallest unit, being a ratio of one rather
// than an amount that ever moved by itself, so whole smallest units are
// not fine enough either. Millionths is what the backend sends, and
// BigInt keeps every digit of it.

import type { Label, Unit } from './types'

/** Millionths of a smallest unit in one smallest unit. */
const MILLIONTHS = 1_000_000n

/** An amount as it arrives from the backend: a decimal count of smallest
 * units, with up to six decimals. Read by moving the point rather than by
 * multiplying, since multiplying would mean going through a number first
 * and losing the digits this is here to keep. */
export const parseAmount = (text: string): bigint => {
  const [whole, fraction = ''] = text.split('.')
  return BigInt(whole + fraction.padEnd(6, '0').slice(0, 6))
}

/**
 * An amount written out, trailing zeros trimmed: 24 BTC reads "24".
 *
 * A known unit is divided into whole coins. An unknown one has no coin to
 * divide into, so the count of smallest units is shown as it is, which is
 * a long number for a token with 18 decimals.
 *
 * Either way, anything below one smallest unit reads as less than one
 * rather than being rounded away, which would look like no money at all.
 */
export const amountText = (millionths: bigint, unit: Unit): string => {
  const decimals = unit.decimals ?? 0
  if (millionths > 0n && millionths < MILLIONTHS) {
    return decimals === 0 ? '<1' : `<0.${'0'.repeat(decimals - 1)}1`
  }
  const per = MILLIONTHS * 10n ** BigInt(decimals)
  const whole = millionths / per
  const rest = (millionths % per) / MILLIONTHS
  const fraction = rest.toString().padStart(decimals, '0').replace(/0+$/, '')
  return fraction === '' ? whole.toString() : `${whole}.${fraction}`
}

/** The same naming its unit, for wherever nothing else names it. An
 * unknown token has no name to give, so the number stands alone. */
export const amountWithUnit = (millionths: bigint, unit: Unit): string =>
  unit.symbol === null
    ? amountText(millionths, unit)
    : `${amountText(millionths, unit)} ${unit.symbol}`

/** How many figures an amount keeps where a column has no room for all of
 * them. Eight tells two amounts apart at a glance, which is all a list of
 * them is read for, and still leaves a few decimal places on the sums a
 * chain actually deals in. */
const ROUGH_FIGURES = 8

/**
 * An amount cut to a few figures, for a narrow column where the whole of
 * it would wrap: 25033.03999999 reads "25033.039" and 0.0031383958 reads
 * "0.0031383958".
 *
 * Only ever for a figure that is also written out somewhere else, since
 * this one is not the exact amount and does not say so.
 */
export const roughAmount = (millionths: bigint, unit: Unit): string => {
  const text = amountText(millionths, unit)
  // Already too small to write, and cutting it further would say nothing.
  if (text.startsWith('<')) return text
  const [whole, fraction = ''] = text.split('.')
  // Below one there is no whole part to spend the figures on, and the
  // leading zeros do not count either, being where the number is rather
  // than what it says.
  const digits = whole === '0'
    ? ROUGH_FIGURES + fraction.length - fraction.replace(/^0+/, '').length
    : ROUGH_FIGURES - whole.length
  const kept = fraction.slice(0, Math.max(0, digits)).replace(/0+$/, '')
  return kept === '' ? whole : `${whole}.${kept}`
}

/** The same naming its unit. */
export const roughWithUnit = (millionths: bigint, unit: Unit): string =>
  unit.symbol === null
    ? roughAmount(millionths, unit)
    : `${roughAmount(millionths, unit)} ${unit.symbol}`

/** An amount as a number, for the geometry and the colours. Exactness is
 * pointless there: a band is a few hundred pixels wide however many
 * digits its amount has. Never use it for anything the reader reads. */
export const approx = (millionths: bigint): number => Number(millionths) / 1e6

/**
 * An address or transaction as it is worth reading: without the prefix
 * naming its chain.
 *
 * The data puts one in front of every id so that two chains can share a
 * table, but it is not part of what a block explorer would show, and the
 * picture is of one chain at a time anyway. Ids keep their prefix
 * everywhere else, being what identifies them.
 */
export const plain = (id: string): string => id.replace(/^\d+_/, '')

export const shortId = (id: string): string => {
  const text = plain(id)
  return text.length > 18 ? `${text.slice(0, 10)}…${text.slice(-4)}` : text
}

export const utc = (seconds: number): string =>
  new Date(seconds * 1000).toISOString().replace('T', ' ').slice(0, 19)

/** The nodes that stand for something other than an address, and what to
 * call them. One table, so that a node reads the same wherever it is
 * named. A site that decided for itself which of these it might meet is
 * how a mint came to be named everywhere and a burn nowhere. */
const SPECIAL = new Map([
  ['mint', '⛏ mint'],
  ['burn', '🔥 burn'],
  ['unrecorded', '❓ unrecorded'],
])

/** A node named in full, for where there is room for a whole address. */
export const fullAddress = (address: string): string =>
  SPECIAL.get(address) ?? plain(address)

/** A node named short enough to sit beside its block in the picture. */
export const shortAddress = (address: string): string => {
  const name = SPECIAL.get(address)
  if (name !== undefined) return name
  const text = plain(address)
  return text.length > 22
    ? `${text.slice(0, 14)}…${text.slice(-6)}`
    : text
}

/** A node named to fit a row of a list, which is tighter still. */
export const shortNode = (address: string): string =>
  SPECIAL.get(address) ?? shortId(address)

/** How long a label can be before it is cut to fit beside a block. */
const NAME_ROOM = 22

/** What a node is called beside its block: what a label service knows it
 * as when it knows anything, and its address otherwise. The name is what
 * a reader recognises, and the address stays a hover away.
 *
 * The seed says so regardless: a name in its place, or the graph's
 * colour coding alone, is not enough to keep it obviously the one node
 * the query is about. */
export const shortName = (
  node: { address: string; kind: string; label?: Label | null },
): string => addSeed(node, node.label == null ? shortAddress(node.address) : labelName(node.label))

/** Whether a node is the seed is a fact about the node, not about whether
 * it happens to carry a label, so this is called wherever a node's name
 * is built rather than folded into any one of them: an address-first
 * display needs it exactly as much as a label-first one does. */
export const addSeed = (node: { kind: string }, name: string): string =>
  node.kind === 'seed' ? `${name} (seed)` : name

const labelName = (label: Label): string =>
  label.name.length > NAME_ROOM ? `${label.name.slice(0, NAME_ROOM - 1)}…` : label.name

/** The concepts worth showing: unknown is the taxonomy's way of saying
 * nothing is known, which is not worth a line of its own. */
export const shownConcepts = (label: Label): string[] =>
  label.concepts.filter((concept) => concept !== 'unknown')

/** A label's own details, written out under the address it belongs to:
 * its name, then what kind of thing it is. Empty when there is nothing to
 * say, which is the caller's cue to leave the line out. Seed status is
 * not repeated here: shortName/fullName already said so on the line this
 * one sits under. */
export const labelLine = (node: { label?: Label | null } | undefined): string => {
  if (node?.label == null) return ''
  return [node.label.name, ...shownConcepts(node.label)].join(' · ')
}
