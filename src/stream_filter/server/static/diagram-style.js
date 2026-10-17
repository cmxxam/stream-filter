export const diagramStyle = `
svg { --map-bg:#f3f7fa; --map-paper:#fff; --map-ink:#19384e; --map-muted:#506c80; --map-line:#9bb7c8; --map-root:#315e7c; --map-topic:#338e95; --map-point:#558277; --map-action:#a16b28; --map-lane:#ffffffb8; }
svg[data-theme="dark"] { --map-bg:#142637; --map-paper:#1b3347; --map-ink:#edf5fb; --map-muted:#b0c7d6; --map-line:#668ca6; --map-root:#87bade; --map-topic:#79c9cb; --map-point:#9ac5b7; --map-action:#e6b575; --map-lane:#ffffff0d; }
.map-surface { fill:var(--map-bg); }
.diagram-lane { fill:var(--map-lane); stroke:var(--map-line); stroke-width:1; }
.diagram-lane-hit { fill:transparent; cursor:pointer; }
.c-mask { fill:var(--map-paper); }
.diagram-node { --node-color:var(--map-point); }
.diagram-node.root { --node-color:var(--map-root); }
.diagram-node.topic { --node-color:var(--map-topic); }
.diagram-node.action { --node-color:var(--map-action); }
.c-frame { fill:transparent; stroke:var(--node-color); stroke-width:1.5; }
.c-accent { fill:var(--node-color); }
.t-primary { fill:var(--map-ink); font-family:system-ui,'PingFang SC','Microsoft YaHei',sans-serif; }
.t-muted { fill:var(--map-muted); font-family:system-ui,'PingFang SC','Microsoft YaHei',sans-serif; }
.diagram-flow { fill:none; stroke:var(--map-line); stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round; stroke-dasharray:8 6; }
.diagram-arrow { fill:var(--map-line); }
.diagram-badge circle { fill:var(--map-topic); stroke:var(--map-paper); stroke-width:1.5; }
.diagram-badge.action circle { fill:var(--map-action); }
.diagram-badge text { fill:#fff; font:600 10px system-ui,'PingFang SC',sans-serif; }
.diagram-node[role="button"], .diagram-badge[role="button"] { cursor:pointer; }
.diagram-node[role="button"]:hover .c-frame, .diagram-node[role="button"]:focus .c-frame { stroke-width:3; }
.diagram-node[role="button"]:focus, .diagram-badge[role="button"]:focus, .diagram-lane-hit:focus { outline:none; }
@media (prefers-reduced-motion: no-preference) {
  @keyframes dash-flow { to { stroke-dashoffset:-28; } }
  .diagram-flow { animation:dash-flow 1.4s linear infinite; }
}
`;
