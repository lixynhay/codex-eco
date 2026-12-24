"""Deterministic bounded query representation for local neural retrieval."""
def neural_query(query):
    if len(query)<=1536:
        return query
    # Preserve the goal, middle requirements and final acceptance criteria.
    middle=len(query)//2
    return query[:600]+"\n…\n"+query[middle-200:middle+200]+"\n…\n"+query[-530:]
