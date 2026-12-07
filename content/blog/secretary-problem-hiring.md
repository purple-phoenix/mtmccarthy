---
title: "The Secretary Problem: A Mathematical Approach to Hiring"
date: "2026-01-07"
category: "Engineering & Hiring"
excerpt: "Explore how the classic 'Secretary Problem' from optimal stopping theory can inform hiring decisions, and learn when to trust the math versus when to trust your intuition."
read_time: "12"
image_url: "/static/images/secretary-problem-hiring.png"
---

The "Secretary Problem" is one of the most famous problems in optimal stopping theory. Also known as the marriage problem or the best-choice problem, it asks: *How do you maximize your chances of selecting the best candidate when you must make decisions sequentially without the ability to go back?*

An early printed version was Martin Gardner's game of googol, played with slips of paper; the hiring framing gave the problem its best-known name. It has fascinating applications to hiring in tech—and equally important limitations that every hiring manager should understand.

## The Problem Setup

Imagine you're hiring for a role and you have **n** candidates to interview. In the classical hiring model, the number of candidates is known, ranks are distinct, arrivals are uniformly random, and you see only relative ranks. The rules are:

1. **Sequential evaluation**: You must interview candidates one at a time in random order
2. **Immediate decisions**: After each interview, you must either accept or reject that candidate
3. **No going back**: Once you reject someone, you can't hire them later
4. **Goal**: Maximize the probability of selecting the best candidate

If you accept too early, you might miss better candidates later. If you wait too long, the best candidate might already be rejected. What's the optimal strategy?

## The Optimal Solution: The 37% Rule

The mathematical solution is elegant: **For a large pool, interview and reject the first 37% of candidates (approximately 1/e, where e is Euler's number ≈ 2.718), then select the first candidate who is better than all previous candidates.**

For a large pool, this strategy gives you approximately a **37% chance** of selecting the best candidate—which sounds low, but is actually optimal when you can't go back. As n grows large, the probability converges to 1/e ≈ 0.368.

### Why 37%?

The mathematics behind this result involves optimizing the probability function. The key insight is that you need to balance:
- **Exploration**: Seeing enough candidates to establish a baseline
- **Exploitation**: Acting on that baseline before running out of options

The 1/e fraction emerges naturally from this optimization. For smaller pools, the optimal percentage varies slightly, but 37% is the asymptotic limit.

## Applying It to Real Hiring

Let's say you're interviewing 10 candidates for a software engineering role. With ten candidates, skip the first three and take the first later candidate who beats those three. This wins about 39.87% of the time:

1. **Interview and reject the first 3 candidates**
2. **Note the best candidate from this "look-see" phase**
3. **Hire the first candidate from the remaining 7 who is better than your best from phase one**

Here's a Python implementation to demonstrate:

```python
import random
from typing import List, Callable

def secretary_problem_hiring(
    candidates: List[float],  # Candidate quality scores
    look_see_percentage: float = 0.37
) -> dict:
    """
    Simulate the secretary problem strategy for hiring.
    
    Args:
        candidates: List of candidate quality scores (higher is better)
        look_see_percentage: Fraction of candidates to interview before setting threshold
        
    Returns:
        Dictionary with selection details
    """
    n = len(candidates)
    if n == 0:
        raise ValueError("Need at least one candidate")
    if not 0 <= look_see_percentage < 1:
        raise ValueError("look_see_percentage must be at least 0 and below 1")
    look_see_count = int(n * look_see_percentage)

    # With no look-see phase, the first candidate is the first record
    if look_see_count == 0:
        return {
            "selected_index": 0,
            "selected_score": candidates[0],
            "threshold": None,
            "best_score": max(candidates),
            "is_best": candidates[0] == max(candidates)
        }

    # Phase 1: Look-see phase - find the best candidate
    threshold = max(candidates[:look_see_count])
    
    # Phase 2: Select first candidate better than threshold
    for i in range(look_see_count, n):
        if candidates[i] > threshold:
            return {
                "selected_index": i,
                "selected_score": candidates[i],
                "threshold": threshold,
                "best_score": max(candidates),
                "is_best": candidates[i] == max(candidates)
            }
    
    # If no one beats the threshold, select the last candidate
    return {
        "selected_index": n - 1,
        "selected_score": candidates[-1],
        "threshold": threshold,
        "best_score": max(candidates),
        "is_best": candidates[-1] == max(candidates)
    }

def theoretical_success(n: int, skip: int) -> float:
    """Exact chance of picking the best when skipping `skip` of `n` candidates."""
    if skip == 0:
        return 1 / n
    return skip / n * sum(1 / i for i in range(skip, n))

# Example: Simulate 1000 hiring processes with 10 candidates
def simulate_hiring(num_simulations=1000, num_candidates=10, look_see_percentage=0.37):
    successes = 0
    for _ in range(num_simulations):
        # Random candidate quality scores
        candidates = [random.random() for _ in range(num_candidates)]
        result = secretary_problem_hiring(candidates, look_see_percentage)
        if result["is_best"]:
            successes += 1

    skip = int(num_candidates * look_see_percentage)
    success_rate = successes / num_simulations
    print(f"Success rate over {num_simulations} simulations: {success_rate:.2%}")
    print(f"Theoretical for n={num_candidates}, skip={skip}: "
          f"{theoretical_success(num_candidates, skip):.2%}")

    return success_rate

# Run simulation
simulate_hiring()
```

## Limitations in Practice

While the mathematics is sound, real-world hiring rarely matches the problem's assumptions:

### 1. **No Going Back**

In reality, you can often make offers to candidates you previously interviewed, especially if you maintain relationships. The "no going back" constraint is usually artificial.

### 2. **Perfect Information**

The problem assumes you can perfectly rank candidates. In practice, candidate evaluation is subjective, noisy, and multi-dimensional. Is the "better" engineer the one with stronger algorithms knowledge, better communication skills, or better cultural fit?

### 3. **Candidate Availability**

Real candidates have timelines. They may accept other offers while you're still in your "look-see" phase, breaking the assumption that all candidates are equally available.

### 4. **Multiple Roles**

If you're hiring for multiple positions, the strategy changes completely. You might want to batch candidates and make multiple offers.

### 5. **Team Dynamics**

Hiring is rarely a solo decision. Team fit, diversity considerations, and collective judgment complicate the simple optimization.

## When the Math Helps

Despite its limitations, the Secretary Problem offers valuable insights:

### Establishing Baselines

The "look-see" phase concept is useful. Interviewing a few candidates before making offers helps calibrate:
- What does "good" look like for this role?
- How competitive is the candidate pool?
- What's the market rate and availability?

### Avoiding Premature Decisions

Under its rules, the math supports a common intuition: **see some candidates before you commit**. The model optimizes the chance of picking the single best candidate, so treat it as a reason to calibrate rather than a rule against early offers.

### Managing Time Pressure

When facing pressure to hire quickly, remember what the model does and does not say. The large-pool cutoff is about 37% of candidates under the model. Use the actual interview process to decide how to spend time.

## Practical Adaptation

A more practical approach might be:

1. **Batch initial interviews**: Interview 3-5 candidates first to establish your baseline
2. **Set clear evaluation criteria**: Make the threshold objective, not just "better than the last"
3. **Maintain relationships**: Keep strong candidates in your pipeline even if you don't hire them immediately
4. **Iterate on the role**: Use early interviews to refine the job description and requirements

## The Broader Lesson

The Secretary Problem teaches us that **optimal strategies exist, but they depend on specific constraints**. When those constraints don't match reality, blind application of the math can be counterproductive.

In software engineering, we face similar situations. Design patterns, architectural principles, and best practices are mathematical or logical constructs. They're powerful when applied appropriately, but dangerous when treated as dogma without considering context.

## Conclusion

The Secretary Problem is a beautiful piece of mathematics that offers insights into hiring—but it's not a hiring playbook. Use it to:
- Understand the value of exploration before exploitation
- Justify time spent on calibration
- Recognize when constraints don't match assumptions

But don't let the math override judgment about team fit, diversity, candidate timelines, or the nuanced reality of finding great engineers. The best hiring strategies combine mathematical insights with human wisdom.

After all, we're not optimizing a function—we're building teams.

