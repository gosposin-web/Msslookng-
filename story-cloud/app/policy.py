"""Application budgets and ordinary, unpaid story reactions."""

VIEW_LIMIT_24H = 777
REACTION_LIMIT_24H = 777
WINDOW_SECONDS = 86400
REACTION_POLICY_VERSION = 4
DEFAULT_REACTION = '👍'
ALTERNATING_REACTIONS = ('❤️', '🔥', '👏', '🎉')


def author_reaction(sequence, premium, premium_sequence=0):
    """Every third confirmed Premium visit reacts; non-Premium always reacts.

    The separate Premium sequence excludes non-Premium and unknown authors.
    Both sequences count confirmed visits with auto reactions enabled, across
    the account's jobs. Existing non-Premium emoji rotation is preserved.
    """
    if premium is None:
        return None
    if premium is True:
        if premium_sequence<=0 or premium_sequence % 3:
            return None
        return ALTERNATING_REACTIONS[(premium_sequence // 3 - 1) % len(ALTERNATING_REACTIONS)], 'premium_third'
    if premium is not False:
        return None
    if sequence % 2 == 0:
        return ALTERNATING_REACTIONS[(sequence // 2 - 1) % len(ALTERNATING_REACTIONS)], 'nonpremium'
    return DEFAULT_REACTION, 'nonpremium'
