from datetime import datetime, timezone
from collections import deque
from typing import Literal
import networkx as nx
from loguru import logger
from ..models import TechnicalFeatures, PolyMarket, GraphSignal


NodeClass = Literal["bear", "bull", "catalyst", "hub", "median"]


def _classify_node(score: float, degree: int) -> NodeClass:
    if degree >= 4:
        return "hub"
    if score > 0.4:
        return "bull"
    if score < -0.4:
        return "bear"
    if abs(score) > 0.25:
        return "catalyst"
    return "median"


class RelationshipGraph:
    """
    Nodes = market snapshots (features + polymarket odds).
    Edges = correlation in signal direction across time.
    Edge score = mispricing signal: how much the graph disagrees with Polymarket odds.
    """

    def __init__(self, window: int = 50) -> None:
        self._g: nx.DiGraph = nx.DiGraph()
        self._history: deque[dict] = deque(maxlen=window)
        self._node_counter = 0

    def update(self, features: TechnicalFeatures, market: PolyMarket) -> GraphSignal:
        snapshot = self._snapshot(features, market)
        self._history.append(snapshot)
        self._rebuild_graph()
        return self._compute_signal(features, market)

    def _snapshot(self, f: TechnicalFeatures, m: PolyMarket) -> dict:
        # RSI-normalized momentum: +1 extreme bull, -1 extreme bear
        rsi_score = (f.rsi_14 - 50) / 50
        macd_score = float(f.macd_hist > 0) * 2 - 1
        ob_score = f.ob_imbalance
        vol_score = min(f.volume_ratio - 1, 1.0)

        raw_score = (rsi_score * 0.3 + macd_score * 0.3 + ob_score * 0.25 + vol_score * 0.15)
        return {
            "id": self._node_counter,
            "score": raw_score,
            "implied_prob": float(m.yes_price),
            "rsi": f.rsi_14,
            "macd_hist": f.macd_hist,
            "ob": f.ob_imbalance,
            "ts": f.timestamp,
        }

    def _rebuild_graph(self) -> None:
        self._g.clear()
        snaps = list(self._history)
        for i, s in enumerate(snaps):
            self._g.add_node(i, **s)

        for i in range(1, len(snaps)):
            prev = snaps[i - 1]
            curr = snaps[i]
            # Edge weight = agreement between consecutive signals
            agreement = 1.0 - abs(curr["score"] - prev["score"])
            self._g.add_edge(i - 1, i, weight=agreement)

            # Cross-connect nodes with similar score (correlation edges)
            for j in range(max(0, i - 10), i - 1):
                other = snaps[j]
                if abs(other["score"] - curr["score"]) < 0.15:
                    self._g.add_edge(j, i, weight=0.5)

    def _compute_signal(self, f: TechnicalFeatures, m: PolyMarket) -> GraphSignal:
        if len(self._history) < 5:
            return self._neutral_signal()

        scores = [s["score"] for s in self._history]
        recent_scores = scores[-10:]

        avg_score = sum(recent_scores) / len(recent_scores)
        implied = float(m.yes_price)

        # Our estimate of true UP probability
        our_prob = 0.5 + avg_score * 0.3
        our_prob = max(0.1, min(0.9, our_prob))

        # Edge = our estimate - market implied
        edge = our_prob - implied

        # Bear vs bull paths
        bear_paths = sum(1 for s in recent_scores if s < -0.1)
        bull_paths = sum(1 for s in recent_scores if s > 0.1)

        # Convergence = consistency of recent signals
        variance = sum((s - avg_score) ** 2 for s in recent_scores) / len(recent_scores)
        convergence = max(0.0, 1.0 - variance * 4)

        # Confidence from convergence + number of nodes
        confidence = convergence * min(1.0, len(self._history) / 30)

        # Node classification based on current score and degree in graph
        nodes = list(self._g.nodes)
        degree = self._g.degree(nodes[-1]) if nodes else 0
        node_class = _classify_node(avg_score, degree)

        logger.debug(
            f"Graph: score={avg_score:.3f} implied={implied:.2f} edge={edge:+.3f} "
            f"class={node_class} conf={confidence:.2f}"
        )

        return GraphSignal(
            timestamp=datetime.now(tz=timezone.utc),
            node_class=node_class,
            edge_score=float(max(-1, min(1, avg_score))),
            confidence=float(confidence),
            active_nodes=len(self._g.nodes),
            bear_paths=bear_paths,
            bull_paths=bull_paths,
            convergence=float(convergence),
        )

    def _neutral_signal(self) -> GraphSignal:
        return GraphSignal(
            timestamp=datetime.now(tz=timezone.utc),
            node_class="median",
            edge_score=0.0,
            confidence=0.0,
            active_nodes=len(self._g.nodes),
            bear_paths=0,
            bull_paths=0,
            convergence=0.0,
        )

    def to_dict(self) -> dict:
        nodes = [
            {"id": n, **self._g.nodes[n], "ts": str(self._g.nodes[n].get("ts", ""))}
            for n in self._g.nodes
        ]
        edges = [
            {"source": u, "target": v, "weight": d.get("weight", 1)}
            for u, v, d in self._g.edges(data=True)
        ]
        return {"nodes": nodes, "edges": edges}
