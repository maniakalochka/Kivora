import { CircleDot, GitCommitHorizontal, GitPullRequest, Tag } from 'lucide-react'

const tiles = [
  { x: 117, y: 116, icon: GitPullRequest, color: '#b58aff', wire: 'M117 116l84 44q9 5 18 0l51-27' },
  {
    x: 478,
    y: 94,
    icon: GitCommitHorizontal,
    color: '#60bbff',
    wire: 'M478 94l-85 45q-9 5-18 0l-42-22',
  },
  {
    x: 102,
    y: 270,
    icon: CircleDot,
    color: '#48dfa2',
    wire: 'M102 270l71-37q9-5 18 0l14 7q9 5 18 0l60-32',
  },
  {
    x: 493,
    y: 256,
    icon: Tag,
    color: '#ffb868',
    wire: 'M493 256l-72-38q-9-5-18 0l-15 8q-9 5-18 0l-48-26',
  },
]

/** An isometric commit graph. The paths are drawn once, then reused for the bevels and light. */
export function Illustration() {
  return (
    <svg
      className="illustration"
      aria-hidden="true"
      viewBox="0 0 600 360"
      fill="none"
      strokeLinejoin="round"
    >
      <defs>
        <pattern id="grid" width="88" height="46" patternUnits="userSpaceOnUse">
          <path d="M0 0l88 46M88 0 0 46" stroke="#5996ff" strokeWidth=".75" opacity=".38" />
        </pattern>
        <radialGradient id="fade">
          <stop offset=".35" stopColor="white" />
          <stop offset="1" stopColor="white" stopOpacity="0" />
        </radialGradient>
        <mask id="edges">
          <ellipse cx="300" cy="182" rx="392" ry="245" fill="url(#fade)" />
        </mask>
        <linearGradient id="face" x2="1" y2="1">
          <stop stopColor="#58b7ff" />
          <stop offset=".48" stopColor="#287aff" />
          <stop offset="1" stopColor="#2445d5" />
        </linearGradient>
        <linearGradient id="side">
          <stop stopColor="#296cf4" />
          <stop offset=".45" stopColor="#1543b8" />
          <stop offset=".5" stopColor="#3383ff" />
          <stop offset=".55" stopColor="#183ca3" />
          <stop offset="1" stopColor="#12238e" />
        </linearGradient>
        <linearGradient id="slate" x2=".4" y2="1">
          <stop stopColor="#2d405e" />
          <stop offset=".65" stopColor="#192438" />
          <stop offset="1" stopColor="#121926" />
        </linearGradient>
        <linearGradient id="metal">
          <stop stopColor="#17253e" />
          <stop offset=".46" stopColor="#182944" />
          <stop offset=".5" stopColor="#395379" />
          <stop offset=".54" stopColor="#142035" />
          <stop offset="1" stopColor="#080e19" />
        </linearGradient>
        <linearGradient id="rim" x2=".5" y2="1">
          <stop stopColor="#b7edff" />
          <stop offset=".65" stopColor="#6ac1ff" />
          <stop offset="1" stopColor="#86dfff" />
        </linearGradient>
        <filter id="glow" x="-100%" y="-100%" width="300%" height="300%">
          <feGaussianBlur stdDeviation="4" />
        </filter>
        <filter id="haze" x="-80%" y="-80%" width="260%" height="260%">
          <feGaussianBlur stdDeviation="16" />
        </filter>
        <path
          id="lid"
          d="M-111 -10 -19 -59Q0 -69 19 -59L111 -10Q130 0 111 10L19 59Q0 69 -19 59L-111 10Q-130 0 -111 -10Z"
        />
        <path
          id="wall"
          d="M-120.5 0V17Q-120.5 23 -111 28L-19 77Q0 87 19 77L111 28Q120.5 23 120.5 17V0Z"
        />
        <g id="floor">
          <use href="#wall" fill="url(#metal)" stroke="#486189" />
          <use href="#lid" fill="url(#slate)" stroke="#7297cc" strokeWidth="1.25" />
          <path
            d="M-104 22 -19 67Q0 77 19 67L104 22"
            stroke="#278aff"
            strokeWidth="5"
            filter="url(#glow)"
          />
          <path d="M-104 22 -19 67Q0 77 19 67L104 22" stroke="#52adff" strokeWidth="1.5" />
          <path d="M-100 24l16 8.5" stroke="#def6ff" strokeWidth="2.5" strokeLinecap="round" />
        </g>
      </defs>
      <g mask="url(#edges)" className="isogrid">
        <rect x="-120" y="-80" width="840" height="530" fill="url(#grid)" />
        <path
          d="M-44 46 440 299 661 184M44 345 528 92M44 207 440 0M88 92 484 299"
          stroke="#467bdf"
          opacity=".55"
          strokeDasharray="2 4"
        />
      </g>
      <ellipse cx="300" cy="203" rx="155" ry="86" fill="#1a70ff" opacity=".2" filter="url(#haze)" />
      {tiles.map(({ x, y, wire, color, icon: Icon }) => (
        <g key={x}>
          <path
            d={wire}
            transform="translate(0 32)"
            stroke={color}
            opacity=".5"
            strokeWidth="5"
            filter="url(#glow)"
          />
          <path d={wire} transform="translate(0 32)" stroke={color} strokeWidth="1.8" />
          <circle
            cx={x < 300 ? x + 63 : x - 63}
            cy={y + (y < 160 ? 65 : -1)}
            r="4"
            fill={color}
            stroke="#111c2b"
            strokeWidth="1.5"
          />
          <g transform={`translate(${x} ${y + 6})`}>
            <ellipse cy="23" rx="42" ry="17" filter="url(#haze)" fill="#070c18" opacity=".65" />
            <g transform="scale(.46 .52)">
              <use href="#wall" fill="url(#metal)" stroke="#546886" strokeWidth="2" />
              <use href="#lid" fill="url(#slate)" stroke="#617694" strokeWidth="2.2" />
              <use
                href="#lid"
                transform="scale(.86)"
                stroke={color}
                strokeOpacity=".22"
                strokeWidth="2"
              />
            </g>
            <g transform="matrix(1 -.51 .95 .54 0 -1)">
              <Icon
                x="-15"
                y="-15"
                size={30}
                stroke={color}
                strokeWidth="3.5"
                filter="url(#glow)"
                opacity=".5"
              />
              <Icon x="-15" y="-15" size={30} stroke={color} strokeWidth="2.5" />
            </g>
          </g>
        </g>
      ))}
      <g transform="translate(300 134)">
        <use href="#lid" y="100" filter="url(#haze)" fill="#071128" />
        <use href="#floor" y="64" />
        <use href="#floor" y="33" />
        <use href="#lid" y="25" filter="url(#glow)" fill="#1c75ff" stroke="#58bcff" strokeWidth="5" />
        <use href="#wall" fill="url(#side)" stroke="#418bff" strokeWidth="1.5" />
        <use href="#lid" fill="url(#face)" stroke="url(#rim)" strokeWidth="2" />
        <use href="#lid" transform="scale(.9)" stroke="#c0eaff" strokeOpacity=".32" />
        <g transform="matrix(1 -.53 1 .53 0 -2)" stroke="white" strokeWidth="7.5">
          <path d="M-25 -19V17M-25 27C-25 -5 25 16 25 -15" />
          <circle cx="-25" cy="-26" r="9" />
          <circle cx="-25" cy="26" r="9" fill="#427fff" />
          <circle cx="25" cy="-24" r="9" />
        </g>
      </g>
      {[
        [80, 182],
        [165, 57],
        [398, 64],
        [551, 196],
        [355, 316],
        [178, 311],
        [251, 53],
        [428, 292],
        [65, 214],
        [518, 151],
        [319, 31],
        [221, 284],
      ].map(([x, y], i) => (
        <g
          key={x}
          transform={`translate(${x} ${y})`}
          fill="#62acff"
          className="spark"
          style={{ animationDelay: i * -0.61 + 's' }}
        >
          <circle r="5" filter="url(#glow)" />
          {i % 3 === 0 ? (
            <path d="M0 -6 1 -1 6 0 1 1 0 6 -1 1 -6 0 -1 -1Z" />
          ) : (
            <circle r={(i % 2) + 1.2} />
          )}
        </g>
      ))}
    </svg>
  )
}
