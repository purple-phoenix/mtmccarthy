---
title: "Your Phone's New Bluetooth Address Doesn't Hide Its Crystal"
date: "2026-11-28"
category: "Security"
excerpt: "Phones change their Bluetooth address every few minutes so they are harder to follow. The radio sending it keeps the same tiny manufacturing flaws the whole time. Here's what a UC San Diego study found when it tried to track phones that way, and how you evaluate a tracker when nobody can give you labels."
read_time: "10"
search_description: "Phones change their Bluetooth address every few minutes so they are harder to follow."
---

Your phone changes its Bluetooth Low Energy address every ten to fifteen minutes. That is a deliberate privacy feature: if the name on the packets keeps changing, a listener cannot follow one device around a building by its address alone.

But an address is only what the phone *says*. The radio saying it is the same piece of hardware before and after the change, and hardware has habits. In 2022 a team at UC San Diego (Hadi Givehchian, Nishant Bhaskar and colleagues) published ["Evaluating Physical-Layer BLE Location Tracking Attacks on Mobile Devices"](https://wcsng.ucsd.edu/files/sp22_paper.pdf) at the IEEE Symposium on Security and Privacy ([IEEE Xplore](https://ieeexplore.ieee.org/document/9833758)). They asked whether those habits are enough to track a phone in the real world, among hundreds of others.

I build test infrastructure for a living, and what I like about this paper is less the attack than the evaluation. It is a matcher that has to be scored in the wild, where nobody can say which packets really came from which phone. Every measurement below comes from the paper. I have not pointed a radio at anything.

If you'd rather watch than read, here is the three-minute version. The animation and narration are AI-generated, and every figure in it comes from the paper.

<div style="position:relative;width:100%;aspect-ratio:16/9;margin:1.5rem 0;border-radius:12px;overflow:hidden;background:#0d1117;">
  <iframe src="https://www.youtube-nocookie.com/embed/VeaE4jRCGZQ" title="Can a phone be tracked by the flaws in its radio? (video explainer)" loading="lazy" style="position:absolute;inset:0;width:100%;height:100%;border:0;" allow="accelerometer; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe>
</div>

## A Clock That Runs a Little Fast

Every Bluetooth chip keeps time with a quartz crystal, and no two crystals are cut exactly alike. Each one runs slightly fast or slightly slow. To get a feel for the scale: a watch that runs 3 parts per million fast gains about a quarter of a second a day (3 millionths of 86,400 seconds is 0.26 seconds).

A radio uses the same crystal to generate its carrier frequency, so the timing error shows up on the air. The device transmits a little off the channel's nominal frequency, and a receiver can measure by how much. This is the carrier frequency offset, or CFO. At Bluetooth's 2.4 GHz, one part per million is about 2.4 kHz (my arithmetic, not the paper's).

The paper pairs it with a second flaw from the same transmitter chain, the I/Q offset, which shifts the whole signal slightly off centre. Neither changes when the address does. Together they make each device a point on a two-dimensional chart.

## Measuring It Was the Hard Part

Wi-Fi fingerprinting of this kind was already known. Bluetooth is harder, and the reason is a nice detail. A Wi-Fi packet opens with 320 known samples that a receiver can measure against. A Bluetooth LE packet has 8. With only those, the paper puts the theoretical limit on frequency offset at about 2 kHz, which is far too coarse to tell neighbours apart.

Their fix is to stop relying on the known part. Decode the whole packet, rebuild a clean copy of what an ideal transmitter would have sent, then distort that copy step by step until it matches what the radio actually heard. The distortions that make it fit are the flaws. Using the whole packet (about 370 samples), the theoretical precision becomes about 40 Hz.

## The Matcher

With the features in hand, the classifier is small. Isolate the target briefly and collect 50 packets. Their mean and spread are the fingerprint. Later, take 10 packets from an unknown address, average them, and measure how far that average sits from the fingerprint, in units of the fingerprint's own spread (a Mahalanobis distance). Under a threshold, call it the target.

Two or three features, a threshold, a decision. Which raises the obvious question: how often is it wrong?

## Evaluating Without Labels

Here is the problem. In a coffee shop full of strangers' phones, nobody hands you a list of which packets belong to which device. The whole point of address rotation is that this list does not exist.

The authors' answer is to borrow labels from the protocol itself. An address is stable for about 15 minutes before it changes. So within a short stretch, packets carrying the same address came from the same device, and packets carrying different addresses came from different ones. That is free ground truth, with one flaw: if a phone rotates its address in the middle of the recording, one device gets counted as two, and the matcher is marked wrong for correctly noticing they are the same.

So they cleaned the labels at the cost of sample size. They kept only stretches of time, at each location, in which no new address appeared and none went quiet. Across six coffee shops, a university library and a food court, that left 162 devices.

Then every device takes a turn as the target. Train on it, run the classifier over all the others, and count how many get mistaken for it. The results, and what I take from how they are reported:

- **Report the distribution, not just the average.** The median device was mistaken for 0.62% of the others. 40% were never mistaken for anything. But a small fraction were confused with as many as 10%. The single overall figure (1.21%) hides that the risk is very uneven.
- **Count both kinds of error.** The matcher missed the true device 2.5% of the time. A tracker that never cries wolf but loses its target is not much use either.
- **Ablate.** Frequency offset alone gave a 2.42% false positive rate. I/Q offset alone gave 19.84%. Together, 1.21%. The weak feature is nearly useless by itself and still halves the error of the strong one, because it separates exactly the devices whose crystals happen to match.

A second, larger collection asked a simpler question: how many devices are one of a kind? They put a receiver by the exit of a room for two 10-hour days a week apart, and dropped any address seen for longer than three minutes, again to avoid counting one phone twice. Of 647 devices, 47.1% (305) had a fingerprint nobody else shared. Roughly half, in other words: a real risk for some devices, no use against others.

## Drift Is Distribution Shift

Crystals drift as they warm, and phones warm up constantly. The authors ran a graphics-heavy game on a Moto G6 and watched its fingerprint move: at 10°C above baseline, the frequency offset had shifted by 7 kHz. Just putting an idle phone in a trouser pocket moved it by 2 kHz. For scale, in the 647-device analysis two devices counted as indistinguishable if they fell in the same cell, and a cell was about 1.3 kHz wide. The I/Q offset, usefully, did not follow temperature.

Here the paper does something I respect. Their field data could not show this effect, because phones sitting in a coffee shop for an hour do not change temperature much. A clean test set that never contains the shift tells you nothing about it. So they said so, and modelled it instead: widen the range of offsets the matcher will accept to cover a given temperature change, and measure how many more strangers now fall inside. The false positive rate climbs quickly, and for a low-quality crystal at 25°C of change the frequency offset becomes useless for identification. Their summary is that temperature can severely limit tracking.

Anyone who has watched a model degrade because production data wandered away from the training set will recognise this. A fingerprint taken on a desk is a snapshot of a moving thing.

## Base Rates: The Crowd of Lookalikes

A fingerprint is only useful if it is rare, and rarity depends on who else is in the room. About 76% of the 162 devices (123) were Apple products. Compared only against each other, Apple devices had a false positive rate of 1.91%. Apple devices compared against everything else: 0.15%. Same maker, similar chips, flaws drawn from a narrower range.

So the matcher's error rate is not a property of the matcher. A phone with an unusual radio stands out anywhere. A popular phone in a room full of the same model is much harder to pick out, and as the paper notes, targets are likely to carry popular phones.

## From Benchmark to Field

The last step is the one most evaluations skip: run the whole thing end to end, on targets you control, somewhere new.

They fingerprinted 17 of their own devices in an office, then two to seven days later took them to a different location and tried to pick them out, using a coffee shop recording for the false alarms. Misses averaged 3.21% and false alarms 3.5%. The two tests are not scored the same way, but both figures are higher than the ones above, which is what you would expect and exactly why it is worth measuring.

Then one person. A volunteer's iPhone was fingerprinted up close, and a receiver was left near their home for an hour while about 30 other devices came and went in range. The volunteer walked in and out twice. The detector's timeline matched the truth except for one false alarm, 50 seconds long, just before the volunteer actually returned.

It did not need exotic equipment either. A $179 hobbyist radio measured the same iPhone's frequency offset with a standard deviation of 114 Hz, against 102 Hz for a $3,400 lab radio.

## No Patch

Because the flaws are baked into the radio hardware, the paper says this cannot be defended against with a simple software or firmware update. The defence they propose is a change to the chipset: add a random, time-varying extra frequency offset so the crystal's own error is hidden. Bluetooth tolerates far larger offsets than that, so packets would still decode. A software-only idea, varying the phone's workload to vary its temperature, would cost battery life, and they say so.

The study itself was built with the dual use in mind. Collection was passive and limited to advertising packets that devices already broadcast to anyone. Full tracking was only ever run on devices the team controlled, plus the one volunteer.

## Try the Trade-off Yourself

The explorer below runs a simple matcher of the same kind on a **simulated** room: two features per device, and a threshold measured in sigma. It is my own toy, not the paper's classifier or data. Every device is generated from a fixed seed.

Because it is a simulation, it can show something a real receiver never can: which links are actually right. Drag the threshold and watch both sides of the trade move. At 2 sigma it links 12 of the 14 true address changes, and one new address gets tied to the wrong phone. Of the 167 pairs heard together, 16 fall within the threshold. Two of those matches come from the same phone advertising under two addresses, so treating every pair heard together as a negative would mislabel those two.

Tighten the threshold to 1 sigma and you get 6 true links and 7 matching pairs heard together. At 4 sigma you catch all 14 changes, with 44 matching pairs heard together. Return to 2 sigma and switch the matcher from fresh readings to whole-life averages. At the same threshold, it links just 3 of the 14 changes.

## A Matter of Luck

Address rotation still does its job against the cheap attack, the listener who only reads addresses. What the study shows is that privacy at one layer does not cover the layers beneath it, and that the fix for this one lives in hardware. The authors' own verdict is measured: the threat is real, but whether a particular phone can be tracked is "essentially a matter of luck".

The evaluation habits are the part I'll carry around. Find the labels the world gives you for free, and clean them even when it costs you sample size. Report the spread, not just the average. Ablate your features. Say plainly what your test set could not contain, and model it. Mind the base rate, because a match in a crowd of lookalikes means little. Then run it end to end somewhere new, and expect the numbers to get worse.
