// Writes the result of the last run on the node: "Held 1 of 4: someone looks under 18". When no image went on, it also
// clears the nodes after it, which would otherwise keep showing the picture of an earlier run.
import { app } from "/scripts/app.js";
import { api } from "/scripts/api.js";

const TYPE = "ModeratorLabsAgeCheck";

function write(node, text) {
  let line = node.widgets?.find((w) => w.name === "result");
  if (!line) {
    line = node.addWidget("text", "result", "", () => {}, { serialize: false }); // not sent with the run
    line.serialize = false; // nor saved in the workflow
  }
  line.value = text;
  node.setDirtyCanvas(true);
}

function clearAfter(node) {
  const graph = node.graph;
  if (graph !== (app.rootGraph ?? app.graph)) return; // inside a subgraph, outputs are filed under other names
  const waiting = [[node, 0]]; // of this node, only the "images" output; of the others, every output
  const done = new Set([node.id]);
  while (waiting.length) {
    const [from, slot] = waiting.pop();
    const outputs = slot === undefined ? from.outputs : [from.outputs[slot]];
    for (const id of (outputs ?? []).flatMap((o) => o?.links ?? [])) {
      const next = graph.getNodeById((graph.getLink?.(id) ?? graph.links[id])?.target_id);
      if (!next || done.has(next.id)) continue;
      done.add(next.id);
      delete app.nodeOutputs?.[next.id];
      next.imgs = undefined; // the classic look draws from here
      waiting.push([next]);
    }
  }
  node.setDirtyCanvas(true, true);
}

app.registerExtension({
  name: "moderatorlabs.age_check",
  setup() {
    api.addEventListener("execution_start", () => {
      for (const node of app.graph.nodes) {
        if (node.type === TYPE && node.widgets?.some((w) => w.name === "result")) write(node, "");
      }
    });
  },
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== TYPE) return;
    const onExecuted = nodeType.prototype.onExecuted;
    nodeType.prototype.onExecuted = function (output) {
      onExecuted?.apply(this, arguments);
      const lines = output?.text ?? []; // several when the images came as a list: a held one is shown first
      if (lines.length) write(this, lines.find((l) => !l.startsWith("Passed")) ?? lines[0]);
      try {
        if (output?.nothing_passed?.length && output.nothing_passed.every(Boolean)) clearAfter(this);
      } catch (e) {
        console.warn("Age Check: could not clear the earlier pictures", e);
      }
    };
  },
});
