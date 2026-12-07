---
title: "Exam Scheduling with Max Flow: Assigning Rooms and Proctors"
date: "2026-04-04"
category: "Algorithms"
excerpt: "How do you assign exams to rooms and proctors simultaneously? Build a flow network, run Edmonds-Karp, and read off the assignments — or discover exactly why it's impossible."
read_time: "15"
search_description: "How do you assign exams to rooms and proctors simultaneously?"
---

It's finals week. You're the department coordinator, and you have 20 exams to schedule. There are 15 rooms available and 6 proctors on duty. Suppose each room is available for one entire exam and each exam needs one room and one proctor. Each proctor can monitor up to 5 exams. With 20 exams and 15 rooms, five room assignments are already impossible. How do you check a schedule like this systematically, and see where it falls short?

You could try brute force — enumerate every possible assignment and check the constraints. But that's combinatorially explosive. You could model it as an integer program and throw a solver at it. But there's a cleaner approach hiding in plain sight: this is a max flow problem.

If you've read the earlier posts on [max flow and Ford-Fulkerson](/blog/max-flow-ford-fulkerson) and the [min-cut max-flow theorem](/blog/min-cut-max-flow-theorem), you already have all the machinery. Here we'll see how a scheduling problem that *doesn't look like* a flow problem can be transformed into one — and how the structure of the resulting network gives us both the solution and insight into what makes scheduling hard.

## The Problem

We have three sets of entities:

- **n exams**: E₁, E₂, ..., Eₙ
- **r rooms**: R₁, R₂, ..., Rᵣ
- **p proctors**: P₁, P₂, ..., Pₚ

And three constraints:

1. Each exam must be assigned **exactly one room and one proctor**
2. Each room can hold **at most one exam**
3. Each proctor can monitor **at most 5 exams**

Every exam needs both a room and a proctor. The question: is there a feasible assignment of all n exams to rooms and proctors? And if so, what is it?

## Modeling as a Flow Network

Give each exam two nodes, one for its room assignment and one for its proctor assignment. Each node receives at most one unit of flow from the source and can send it only to resources of its own type. This works because which rooms an exam can use is independent of who can proctor it.

**Nodes**

- A **source** S
- A **room need** Eᵢr and a **proctor need** Eᵢp for each exam i
- A **room node** Rⱼ for each room j
- A **proctor node** Pₖ for each proctor k
- A **sink** T

**Edges**

- **S → Eᵢr** and **S → Eᵢp**, each with capacity **1**
- **Eᵢr → Rⱼ** with capacity **1** for each compatible exam-room pair
- **Eᵢp → Pₖ** with capacity **1** for each compatible exam-proctor pair
- **Rⱼ → T** with capacity **1** for each room
- **Pₖ → T** with capacity **5** for each proctor

### Why This Works

Every valid schedule gives a flow of **2n**. Send one unit along each exam's room path and one along its proctor path. The room and proctor edges into T enforce the resource limits.

Conversely, a flow of **2n** fills all 2n edges out of S. Edmonds-Karp preserves integer flows, so each room need sends its unit to exactly one room and each proctor need sends its unit to exactly one proctor. Read the assignments from the resource edges carrying flow.

A flow below **2n** means some needs are unmet. An exam can receive just one resource, so the flow value counts assigned resources. Count the exams with both resources to find how many are fully assigned in that result. A maximum partial flow need not maximize the number of fully assigned exams.

## A Worked Example

Take **4 exams, 4 rooms, and 2 proctors**, with every exam compatible with every room and proctor. The target flow is **8**.

| Edge group | Number of edges | Capacity per edge |
|------------|-----------------|-------------------|
| S → E1r through E4r, S → E1p through E4p | 8 | 1 |
| E1r through E4r → R1 through R4 | 16 | 1 |
| E1p through E4p → P1 and P2 | 8 | 1 |
| R1 through R4 → T | 4 | 1 |
| P1 and P2 → T | 2 | 5 |

That's **38 forward edges**, with a reverse edge for each in the residual graph.

With one BFS tie-breaking order, the algorithm can take these paths, each with a bottleneck of 1:

1. **S → E1r → R1 → T**
2. **S → E2r → R2 → T**
3. **S → E3r → R3 → T**
4. **S → E4r → R4 → T**
5. **S → E1p → P1 → T**
6. **S → E2p → P1 → T**
7. **S → E3p → P1 → T**
8. **S → E4p → P1 → T**

The flow reaches **8**, so every exam has both resources. The four exams use rooms R1 through R4 respectively, and proctor P1 covers all four within the limit of five.

## Python Implementation

This implementation builds the network with all exam-room and exam-proctor pairs allowed.

```python
from collections import deque


def edmonds_karp(graph, source, sink):
    """Edmonds-Karp max flow algorithm (BFS augmenting paths)."""
    max_flow = 0
    while True:
        parent = bfs(graph, source, sink)
        if parent is None:
            break
        # Find bottleneck
        path_flow = float('inf')
        v = sink
        while v != source:
            u = parent[v]
            path_flow = min(path_flow, graph[u][v])
            v = u
        # Update residual graph
        v = sink
        while v != source:
            u = parent[v]
            graph[u][v] -= path_flow
            graph[v][u] += path_flow
            v = u
        max_flow += path_flow
    return max_flow


def bfs(graph, source, sink):
    """BFS to find shortest augmenting path."""
    parent = {source: None}
    queue = deque([source])
    while queue:
        u = queue.popleft()
        for v, cap in graph[u].items():
            if v not in parent and cap > 0:
                parent[v] = u
                if v == sink:
                    return parent
                queue.append(v)
    return None


def schedule_exams(num_exams, num_rooms, num_proctors, max_per_proctor=5):
    """
    Build a flow network and find an exam schedule.

    Returns:
        (feasible, assignments, max_flow) where assignments is a list of
        (exam, room, proctor) tuples if feasible, else partial info.
    """
    S = 'S'
    T = 'T'
    exams = [f'E{i+1}' for i in range(num_exams)]
    rooms = [f'R{i+1}' for i in range(num_rooms)]
    proctors = [f'P{i+1}' for i in range(num_proctors)]

    room_needs = [f'{e}r' for e in exams]
    proctor_needs = [f'{e}p' for e in exams]
    all_nodes = [S, *room_needs, *proctor_needs, *rooms, *proctors, T]
    graph = {u: {} for u in all_nodes}

    def add_edge(u, v, capacity):
        graph[u][v] = capacity
        graph[v][u] = 0

    for need in room_needs:
        add_edge(S, need, 1)
        for room in rooms:
            add_edge(need, room, 1)
    for need in proctor_needs:
        add_edge(S, need, 1)
        for proctor in proctors:
            add_edge(need, proctor, 1)

    for room in rooms:
        add_edge(room, T, 1)
    for proctor in proctors:
        add_edge(proctor, T, max_per_proctor)

    # Save original capacities for flow extraction
    original = {u: dict(v) for u, v in graph.items()}

    # Run max flow
    max_flow = edmonds_karp(graph, S, T)
    target = 2 * num_exams
    feasible = (max_flow == target)

    # Extract assignments from flow (original capacity - residual capacity)
    assignments = []
    for e, room_need, proctor_need in zip(exams, room_needs, proctor_needs):
        room = None
        proctor = None
        for r in rooms:
            flow = original[room_need][r] - graph[room_need][r]
            if flow > 0:
                room = r
                break
        for p in proctors:
            flow = original[proctor_need][p] - graph[proctor_need][p]
            if flow > 0:
                proctor = p
                break
        assignments.append((e, room, proctor))

    return feasible, assignments, max_flow


# Example: 4 exams, 4 rooms, 2 proctors
feasible, assignments, flow = schedule_exams(4, 4, 2)
print(f"Max flow: {flow} (target: {2*4})")
print(f"Feasible: {feasible}\n")

if feasible:
    print("Schedule:")
    for exam, room, proctor in assignments:
        print(f"  {exam} → {room}, {proctor}")
else:
    print("Infeasible! Not all exams can be assigned.")
    print("Partial assignments:")
    for exam, room, proctor in assignments:
        status = []
        if room: status.append(room)
        else: status.append("NO ROOM")
        if proctor: status.append(proctor)
        else: status.append("NO PROCTOR")
        print(f"  {exam} → {', '.join(status)}")
```

Running this:

```
Max flow: 8 (target: 8)
Feasible: True

Schedule:
  E1 → R1, P1
  E2 → R2, P1
  E3 → R3, P1
  E4 → R4, P1
```

### Infeasible Case

What happens with 4 exams, 3 rooms, 2 proctors?

```python
feasible, assignments, flow = schedule_exams(4, 3, 2)
print(f"Max flow: {flow} (target: {2*4})")
print(f"Feasible: {feasible}")
```

```
Max flow: 7 (target: 8)
Feasible: False
```

All four exams can get a proctor, but only three can get a room. The result has seven resource assignments, three fully assigned exams, and one exam with a proctor still waiting for a room.

## What the Min Cut Reveals

After max flow, find the nodes still reachable from S through edges with positive residual capacity. The original edges leaving that reachable set form a [minimum cut](/blog/min-cut-max-flow-theorem), with total capacity equal to the max flow.

With four exams and three rooms, S can still reach E4r, which has no room. From E4r it can reach all three rooms and, through reverse edges, the other room needs. The cut crosses the **three room-to-sink edges** and the **four source-to-proctor-need edges**, each with capacity 1. The room side supplies three of the four units it needs. Adding a fourth compatible room fixes that shortfall.

The cut can also expose a compatibility bottleneck. For example, if two exams can use only the same room, their room needs compete for that room's single unit of capacity even if other rooms are empty.

## Complexity

For n exams, r rooms, and p proctors, with every pair compatible:

- **Nodes**: V = 2n + r + p + 2
- **Forward edges**: E = 2n + nr + np + r + p

The residual graph adds one reverse edge per forward edge. In the Python implementation, each BFS scans adjacency lists in O(V + E) time. Edmonds-Karp has a general O(VE²) bound, but here every successful search pushes one unit because every edge out of S has capacity 1. There are at most 2n successful searches and one final search, for an **O(n(V + E))** time bound when n ≥ 1.

## Extensions

The basic model generalizes naturally:

### Time Slots
If each exam already has a time slot, give every room a separate node of capacity 1 for each slot. Connect each exam's room need only to room nodes in its slot. If proctors cannot supervise simultaneous exams, give each proctor a capacity-one node per slot connected to a total-load node. Choosing times jointly with rooms and proctors requires additional constraints.

### Room Capacity Constraints
Some rooms are lecture halls (200 seats), others are seminar rooms (30 seats). Connect the exam's room need Eᵢr only to rooms that have enough seats.

### Proctor Preferences
If proctor P₁ can't monitor exam E₃ (maybe a conflict of interest), omit the E₃p → P₁ edge. If the schedule becomes infeasible, the min cut can show a group of proctor needs with too little compatible capacity.

### Weighted Preferences
Use **minimum-cost max flow** to prefer certain room-exam or proctor-exam pairings. Put costs on assignment edges to find the lowest-cost flow among flows of the maximum value.

### Proctor Load Balancing
The basic model allows one proctor to take all 5 exams while another takes none. To balance the load, use minimum-cost max flow with increasing costs for each additional assignment to the same proctor.

## The Bigger Picture

This construction applies when each task needs one resource of each type and the choices are independent. For example, games with fixed times can use separate needs for a venue and a referee when referee eligibility is independent of the venue.

The flow value answers whether every need can be filled. The edges carrying flow give the assignments, and the min cut shows where capacity falls short.

For the algorithm itself, see [Max Flow: Finding the Maximum Through a Network](/blog/max-flow-ford-fulkerson). For the duality that makes bottleneck analysis possible, see [Min Cut and the Max-Flow Min-Cut Theorem](/blog/min-cut-max-flow-theorem).
