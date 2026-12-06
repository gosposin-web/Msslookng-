"""Application budgets and ordinary, unpaid story reactions."""

VIEW_LIMIT_24H = 777
REACTION_LIMIT_24H = 777
WINDOW_SECONDS = 86400
REACTION_POLICY_VERSION = 2
DEFAULT_REACTION = '👍'
ALTERNATING_REACTIONS = ('❤️', '🔥', '👏', '🎉')


def author_reaction(sequence, premium):
    """Even authors alternate emojis; other non-Premium authors get the default.

    Sequence counts confirmed author visits with auto reactions enabled, across
    the account's jobs. Unknown Premium status never enables an effect.
    """
    if premium is None:
        return None
    if sequence % 2 == 0:
        return ALTERNATING_REACTIONS[(sequence // 2 - 1) % len(ALTERNATING_REACTIONS)], 'alternating'
    return (DEFAULT_REACTION, 'nonpremium') if premium is False else None
