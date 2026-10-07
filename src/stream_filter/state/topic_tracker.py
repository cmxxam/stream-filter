from collections import deque


class TopicTracker:
    """话题追踪：维护候选话题列表与当前话题，检测切换。

    话题由 choice 层的判定驱动：连续多次判到同一非闲聊话题才确认切换，
    避免单句噪声把话题抖来抖去。切换事件用于触发慢速缓冲区刷出（换话题先出摘要）。
    """

    def __init__(self, topics: dict[str, str], confirm_votes: int = 3, history: int = 10):
        if not topics:
            raise ValueError("话题列表不能为空")
        self.topics = dict(topics)
        self.confirm_votes = confirm_votes
        self._votes = deque(maxlen=history)
        self.current = next(iter(topics))
        self._confirmed_current = self.current

    def observe(self, chosen: str) -> dict | None:
        """喂入 choice 层的选择结果，话题确认切换时返回切换事件。

        current 只跟随确认后的切换移动，单次观察不生效，避免抖动。
        """
        self._votes.append(chosen)
        if chosen == "其他闲聊":
            return None
        streak = 0
        for vote in reversed(self._votes):
            if vote == chosen:
                streak += 1
            else:
                break
        if streak >= self.confirm_votes and chosen != self._confirmed_current:
            previous, self._confirmed_current = self._confirmed_current, chosen
            self.current = chosen
            return {"event": "topic_switch", "from": previous, "to": chosen}
        return None

    def add_topic(self, name: str, description: str) -> None:
        if name in self.topics:
            raise ValueError(f"话题已存在: {name}")
        if len(self.topics) >= 10:
            raise ValueError("话题数已达上限 10，choice 选项过多会稀释判定")
        self.topics[name] = description
