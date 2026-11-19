"""Domain events each bounded context publishes, one module per publishing context.

The modules here are the contexts' published language: other contexts import the event classes
to react to them, never the publisher's services. ``subscriptions`` wires the reactions.
"""
