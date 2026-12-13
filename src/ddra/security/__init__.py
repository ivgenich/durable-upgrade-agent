"""Security gates that run outside the model, after the agent finishes.

Every gate is a pure function over bytes that returns findings with reason codes; none of them raise on bad input.
"""
