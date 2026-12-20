import { useId } from 'react';
import type { MascotKind } from '../api/types';

/** How the assistant feels right now; the chat sets it from what Grove is doing. */
export type MascotMood = 'idle' | 'thinking' | 'waiting' | 'happy' | 'oops';

type MascotProps = {
  kind: MascotKind;
  color: string;
  size: number;
  label?: string;
  mood?: MascotMood;
  // False for rows of choices (Customize), where many moving faces would be busy.
  animated?: boolean;
};

// Below this size the character only blinks: breathing and tilting look like jitter.
const MIN_MOVING_SIZE = 40;
const INK = '#1E2422';
const BLUSH = '#F59FB5';
const PIXEL_SIZE = 1.02;

// Original pixel pets, 10 x 10: a = main colour, d = dark, w = white, p = pink, y = yellow.
const PETS: Partial<Record<MascotKind, string[]>> = {
  fox: [
    'a........a',
    'aa......aa',
    'aaaaaaaaaa',
    'aadaaaadaa',
    'awwwaawwwa',
    '.wwwddwww.',
    '..wwwwww..',
    '..aaaaaa..',
    '.aaaaaaaa.',
    '.aa....aa.',
  ],
  owl: [
    '.aa....aa.',
    '.aaaaaaaa.',
    'aawwaawwaa',
    'awdwaawdwa',
    'aawwyywwaa',
    'aaaayyaaaa',
    'aawawawaaa',
    'aaawawawaa',
    '.aaaaaaaa.',
    '..yy..yy..',
  ],
  frog: [
    '.ww....ww.',
    'wdwa..awdw',
    'awwaaaawwa',
    'aaaaaaaaaa',
    'apaaaaaapa',
    'adaaaaaada',
    'aaddddddaa',
    '.aaaaaaaa.',
    'aa.aaaa.aa',
    'a........a',
  ],
  bunny: [
    '.aw....wa.',
    '.aw....wa.',
    '.aw....wa.',
    '.aaaaaaaa.',
    'aaaaaaaaaa',
    'aadaaaadaa',
    'apaaddaapa',
    'aaaaaaaaaa',
    '.aaaaaaaa.',
    '..ww..ww..',
  ],
};
const PIXEL_COLOURS: Record<string, string> = {
  d: INK,
  w: '#FFFFFF',
  p: BLUSH,
  y: '#FFD45A',
};
// Where the eyes look in each mood (thinking: up and away; waiting: down at the card).
const LOOK: Record<MascotMood, [number, number]> = {
  idle: [0, 0],
  thinking: [2, -3],
  waiting: [2.5, 2],
  happy: [0, 0],
  oops: [0, 1],
};

type Pixel = { x: number; y: number; fill: string };

/** The coloured squares of a pixel pet, or an empty list for the drawn characters. */
function petPixels(kind: MascotKind, color: string): Pixel[] {
  const rows = PETS[kind] ?? [];
  return rows.flatMap((row, y) =>
    [...row].flatMap((cell, x) =>
      cell === '.' ? [] : [{ x, y, fill: cell === 'a' ? color : PIXEL_COLOURS[cell] }],
    ),
  );
}

/** Mixes a "#RRGGBB" colour towards another by `amount` (0–1), for shading. */
function mixColor(color: string, towards: string, amount: number): string {
  const channel = (hex: string, index: number) =>
    parseInt(hex.slice(1 + index * 2, 3 + index * 2), 16);
  const parts = [0, 1, 2].map((index) => {
    const value =
      channel(color, index) + (channel(towards, index) - channel(color, index)) * amount;
    return Math.round(value).toString(16).padStart(2, '0');
  });
  return `#${parts.join('')}`;
}

/** Grove's character or pet in the owner's colour: shaded, blinking, and showing a mood. */
export function Mascot({ kind, color, size, label, mood = 'idle', animated = true }: MascotProps) {
  // Each drawing needs its own gradient ids, as several mascots can be on one page.
  const id = useId().replace(/[^a-zA-Z0-9]/g, '');
  const pixels = petPixels(kind, color);
  const a11y = label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true };
  const classes = ['mascot', `mascot--${mood}`];
  if (animated) classes.push('mascot--blinks');
  if (animated && size >= MIN_MOVING_SIZE) classes.push('mascot--alive');
  return (
    <span {...a11y} className={classes.join(' ')} style={{ width: size, height: size }}>
      <svg viewBox="0 0 100 100" width="100%" height="100%" aria-hidden="true">
        <defs>
          <radialGradient id={`${id}-body`} cx="34%" cy="28%" r="78%">
            <stop offset="0" stopColor={mixColor(color, '#FFFFFF', 0.42)} />
            <stop offset="0.55" stopColor={color} />
            <stop offset="1" stopColor={mixColor(color, '#000000', 0.24)} />
          </radialGradient>
        </defs>
        <ellipse className="mascot__shadow" cx="50" cy="96" rx="25" ry="3.2" />
        <g className="mascot__figure">
          {pixels.length > 0 ? (
            <PixelPet pixels={pixels} />
          ) : (
            <Character kind={kind} body={`url(#${id}-body)`} tint={color} mood={mood} />
          )}
        </g>
        {mood === 'thinking' && <ThoughtDots />}
        {mood === 'oops' && <SweatDrop />}
      </svg>
    </span>
  );
}

function PixelPet({ pixels }: { pixels: Pixel[] }) {
  return (
    <g transform="translate(9 6) scale(8.2)" shapeRendering="crispEdges">
      {pixels.map((pixel) => (
        <rect
          key={`${pixel.x}-${pixel.y}`}
          x={pixel.x}
          y={pixel.y}
          width={PIXEL_SIZE}
          height={PIXEL_SIZE}
          fill={pixel.fill}
        />
      ))}
    </g>
  );
}

/** Three dots rising beside the head while Grove is working on a reply. */
function ThoughtDots() {
  return (
    <g className="mascot__dots" fill={INK}>
      <circle cx="80" cy="22" r="3.2" />
      <circle cx="88" cy="14" r="3.8" />
      <circle cx="96" cy="5" r="4.4" />
    </g>
  );
}

/** A little drop of worry when something went wrong. */
function SweatDrop() {
  return (
    <path
      className="mascot__drop"
      d="M80 30 C80 30 74 38 74 42 A6 6 0 0 0 86 42 C86 38 80 30 80 30 Z"
      fill="#8FD3F5"
      stroke="#4AA8D8"
      strokeWidth="1.2"
    />
  );
}

type FaceProps = {
  mood: MascotMood;
  eyes: [number, number];
  eyeY: number;
  eyeRx: number;
  eyeRy: number;
  mouthY: number;
  mouthWidth: number;
  blushY?: number;
  blushOffset?: number;
};

/** Eyes, mouth and cheeks, which change with the mood. Shared by every drawn character. */
function Face({
  mood,
  eyes,
  eyeY,
  eyeRx,
  eyeRy,
  mouthY,
  mouthWidth,
  blushY,
  blushOffset = 19,
}: FaceProps) {
  const [lookX, lookY] = LOOK[mood];
  const centre = (eyes[0] + eyes[1]) / 2;
  const half = mouthWidth / 2;
  return (
    <>
      <g className="mascot__look" style={{ transform: `translate(${lookX}px, ${lookY}px)` }}>
        <g className="mascot__eyes">
          {eyes.map((x) =>
            mood === 'happy' ? (
              <path
                key={x}
                d={`M${x - eyeRx - 1} ${eyeY + 1} Q${x} ${eyeY - eyeRy - 2} ${x + eyeRx + 1} ${eyeY + 1}`}
                fill="none"
                stroke={INK}
                strokeWidth="2.8"
                strokeLinecap="round"
              />
            ) : (
              <g key={x}>
                <ellipse cx={x} cy={eyeY} rx={eyeRx} ry={eyeRy} fill={INK} />
                <circle
                  cx={x + eyeRx * 0.35}
                  cy={eyeY - eyeRy * 0.4}
                  r={Math.max(eyeRx * 0.32, 0.9)}
                  fill="#FFFFFF"
                />
              </g>
            ),
          )}
        </g>
      </g>
      <Mouth mood={mood} x={centre} y={mouthY} half={half} />
      {blushY !== undefined && mood !== 'oops' && (
        <>
          <ellipse
            cx={centre - blushOffset}
            cy={blushY}
            rx="5"
            ry="3"
            fill={BLUSH}
            opacity={mood === 'happy' ? 0.9 : 0.6}
          />
          <ellipse
            cx={centre + blushOffset}
            cy={blushY}
            rx="5"
            ry="3"
            fill={BLUSH}
            opacity={mood === 'happy' ? 0.9 : 0.6}
          />
        </>
      )}
    </>
  );
}

function Mouth({ mood, x, y, half }: { mood: MascotMood; x: number; y: number; half: number }) {
  if (mood === 'happy') {
    return (
      <path
        d={`M${x - half - 1} ${y - 1} Q${x} ${y + half * 1.5} ${x + half + 1} ${y - 1} Z`}
        fill={INK}
      />
    );
  }
  const stroke = { fill: 'none', stroke: INK, strokeWidth: 2.8, strokeLinecap: 'round' as const };
  if (mood === 'oops')
    return <path d={`M${x - half} ${y + 2} Q${x} ${y - 3} ${x + half} ${y + 2}`} {...stroke} />;
  if (mood === 'thinking')
    return <path d={`M${x - half * 0.5} ${y + 1} L${x + half * 0.6} ${y}`} {...stroke} />;
  if (mood === 'waiting')
    return <ellipse cx={x} cy={y + 1} rx={half * 0.35} ry={half * 0.45} fill={INK} />;
  return <path d={`M${x - half} ${y} Q${x} ${y + half * 0.85} ${x + half} ${y}`} {...stroke} />;
}

type CharacterProps = { kind: MascotKind; body: string; tint: string; mood: MascotMood };

function Character({ kind, body, tint, mood }: CharacterProps) {
  switch (kind) {
    case 'acorn':
      return <Acorn body={body} mood={mood} />;
    case 'mushroom':
      return <Mushroom body={body} mood={mood} />;
    case 'firefly':
      return <Firefly body={body} mood={mood} />;
    case 'cactus':
      return <Cactus body={body} tint={tint} mood={mood} />;
    case 'pebble':
      return <Pebble body={body} mood={mood} />;
    default:
      return <Sprout body={body} mood={mood} />;
  }
}

type PartProps = { body: string; mood: MascotMood };

/** A soft shine on the upper left, which makes the shapes read as round. */
function Shine({ cx, cy, rx, ry }: { cx: number; cy: number; rx: number; ry: number }) {
  return <ellipse cx={cx} cy={cy} rx={rx} ry={ry} fill="#FFFFFF" opacity="0.38" />;
}

function Sprout({ body, mood }: PartProps) {
  return (
    <>
      <path d="M50 30 C50 16 60 8 74 8 C74 21 65 29 50 30Z" fill="#3CB57F" />
      <path d="M50 33 C49 20 39 13 28 15 C28 26 36 33 50 33Z" fill="#62D19E" />
      <ellipse cx="50" cy="62" rx="33" ry="31" fill={body} />
      <Shine cx={37} cy={47} rx={10} ry={6} />
      <Face
        mood={mood}
        eyes={[40, 60]}
        eyeY={61}
        eyeRx={4}
        eyeRy={5.5}
        mouthY={72}
        mouthWidth={14}
        blushY={70}
      />
    </>
  );
}

function Acorn({ body, mood }: PartProps) {
  return (
    <>
      <ellipse cx="50" cy="63" rx="29" ry="30" fill={body} />
      <Shine cx={39} cy={62} rx={7} ry={4.5} />
      <rect x="47" y="12" width="6" height="14" rx="3" fill="#6E4527" />
      <path d="M17 50 C17 24 83 24 83 50 C83 54 17 54 17 50Z" fill="#8A5A35" />
      <path
        d="M26 40 L74 40 M22 47 L78 47"
        stroke="#6E4527"
        strokeWidth="2.5"
        strokeLinecap="round"
      />
      <ellipse cx="38" cy="34" rx="9" ry="3.5" fill="#FFFFFF" opacity="0.18" />
      <Face
        mood={mood}
        eyes={[41, 59]}
        eyeY={66}
        eyeRx={4}
        eyeRy={5}
        mouthY={77}
        mouthWidth={12}
        blushY={74}
        blushOffset={17}
      />
    </>
  );
}

function Mushroom({ body, mood }: PartProps) {
  return (
    <>
      <rect x="32" y="46" width="36" height="44" rx="16" fill="#F6EBDD" />
      <Face
        mood={mood}
        eyes={[43, 57]}
        eyeY={67}
        eyeRx={3.5}
        eyeRy={4.5}
        mouthY={76}
        mouthWidth={10}
      />
      <path d="M8 54 C8 14 92 14 92 54 C92 61 8 61 8 54Z" fill={body} />
      <circle cx="30" cy="38" r="7" fill="#FFFFFF" opacity="0.9" />
      <circle cx="55" cy="27" r="5.5" fill="#FFFFFF" opacity="0.9" />
      <circle cx="72" cy="44" r="6" fill="#FFFFFF" opacity="0.9" />
    </>
  );
}

function Firefly({ body, mood }: PartProps) {
  return (
    <>
      <circle className="mascot__glow" cx="50" cy="84" r="15" fill="#FFE27A" opacity="0.35" />
      <circle cx="50" cy="83" r="9" fill="#FFE27A" />
      <ellipse
        cx="29"
        cy="38"
        rx="15"
        ry="10"
        fill="#FFFFFF"
        opacity="0.75"
        transform="rotate(-25 29 38)"
      />
      <ellipse
        cx="71"
        cy="38"
        rx="15"
        ry="10"
        fill="#FFFFFF"
        opacity="0.75"
        transform="rotate(25 71 38)"
      />
      <path d="M43 34 L36 18 M57 34 L64 18" stroke={INK} strokeWidth="2.5" strokeLinecap="round" />
      <circle cx="36" cy="17" r="3.5" fill={INK} />
      <circle cx="64" cy="17" r="3.5" fill={INK} />
      <circle cx="50" cy="57" r="26" fill={body} />
      <Shine cx={40} cy={46} rx={8} ry={5} />
      <Face
        mood={mood}
        eyes={[42, 58]}
        eyeY={57}
        eyeRx={3.8}
        eyeRy={5}
        mouthY={67}
        mouthWidth={12}
        blushY={65}
        blushOffset={16}
      />
    </>
  );
}

function Cactus({ body, tint, mood }: PartProps & { tint: string }) {
  return (
    <>
      <rect x="18" y="40" width="14" height="26" rx="7" fill={tint} />
      <rect x="26" y="56" width="12" height="10" rx="3" fill={tint} />
      <rect x="68" y="34" width="14" height="24" rx="7" fill={tint} />
      <rect x="62" y="48" width="12" height="10" rx="3" fill={tint} />
      <rect x="34" y="26" width="32" height="62" rx="16" fill={body} />
      <Shine cx={42} cy={38} rx={4} ry={7} />
      <rect x="28" y="84" width="44" height="12" rx="4" fill="#C97B4E" />
      <circle cx="50" cy="24" r="7.5" fill={BLUSH} />
      <circle cx="50" cy="24" r="3" fill="#FFE27A" />
      <Face
        mood={mood}
        eyes={[44, 56]}
        eyeY={52}
        eyeRx={3.5}
        eyeRy={4.5}
        mouthY={61}
        mouthWidth={10}
      />
    </>
  );
}

function Pebble({ body, mood }: PartProps) {
  return (
    <>
      <path d="M50 34 C50 24 57 18 66 18 C66 27 60 33 50 34Z" fill="#3CB57F" />
      <ellipse cx="50" cy="62" rx="36" ry="29" fill={body} />
      <Shine cx={35} cy={48} rx={10} ry={5} />
      <circle
        cx="39"
        cy="60"
        r="9"
        fill="#FFFFFF"
        fillOpacity="0.35"
        stroke={INK}
        strokeWidth="3"
      />
      <circle
        cx="61"
        cy="60"
        r="9"
        fill="#FFFFFF"
        fillOpacity="0.35"
        stroke={INK}
        strokeWidth="3"
      />
      <path d="M48 60 L52 60" stroke={INK} strokeWidth="3" />
      <Face
        mood={mood}
        eyes={[39, 61]}
        eyeY={61}
        eyeRx={2.6}
        eyeRy={2.6}
        mouthY={75}
        mouthWidth={10}
      />
    </>
  );
}
