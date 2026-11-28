---
title: "Your Phone's New Bluetooth Address Doesn't Hide Its Crystal"
date: "2026-11-28"
category: "Security"
excerpt: "Phones change their Bluetooth address every few minutes so they are harder to follow. The quartz crystal inside keeps the same tiny frequency error the whole time. Here's how that fingerprint works, and how you evaluate a matcher when nobody can give you labels."
read_time: "10"
---

Your phone changes its Bluetooth Low Energy address every few minutes. That is a deliberate privacy feature: if the name on the packets keeps changing, a listener cannot follow one device around a building by its address alone.

But an address is only what the phone *says*. The radio saying it is the same piece of hardware before and after the change, and hardware has habits. This week a hobbyist who goes by [MusiThang](https://x.com/lszlvctr/status/2126726564998005087), the creator of the open-source radio tool [sdrtop](https://github.com/musithang/sdrtop), published a small page called ["The flaw in the quartz"](https://github.com/musithang/sdrtop/blob/main/research/quartz/README.md) that makes one of those habits visible. It plots nearby devices by a physical error in their transmitter, and when one address goes quiet and a new one starts in the same spot, it draws a dashed line and asks: **NEW ADDRESS, SAME QUARTZ?**

The effect is not new. It was studied at scale in a 2022 UC San Diego paper, which I'll get to. What caught my attention is the question mark. I build test infrastructure for a living, and this page is a tidy example of a problem I care about: a matcher that has to be evaluated with no ground truth. All the measurements below come from the author's published recording and write-up. I have not pointed a radio at anything.

## A Clock That Runs a Little Fast

Every Bluetooth chip keeps time with a quartz crystal, and no two crystals are cut exactly alike. Each one runs slightly fast or slightly slow, by an amount measured in parts per million (ppm). To get a feel for the scale: a watch that runs 3 ppm fast gains about a quarter of a second a day (3 millionths of 86,400 seconds is 0.26 seconds).

A radio uses the same crystal to generate its carrier frequency, so the timing error shows up on the air. The device transmits a little off the channel's nominal frequency, and a receiver can measure by how much. This is the carrier frequency offset. It differs from device to device, it drifts slowly with temperature, and, crucially, it does not change when the address does.

## The Matcher

The page turns that into a simple decision rule, described in its [method notes](https://github.com/musithang/sdrtop/blob/main/research/quartz/METHOD.md). Each device gets two numbers:

- **Crystal offset, in ppm.** Measured on every packet and averaged, so the uncertainty shrinks as a device keeps talking.
- **Modulation index.** How far the transmitter swings its frequency to send a bit. This depends mostly on the radio chip and its tuning, so it can separate devices the offset alone would not.

Then the rule: when an old address has gone quiet and a new one from the same maker starts within half a minute, compare the two. If they sit within 2 combined sigma of each other on both measures together, draw the line.

One real example from the author's 15-minute recording. An Apple address that had been rotating went quiet 6 minutes 44 seconds in. One second later a new Apple address started. Over its last minute the old address read +4.68 ppm (sigma 0.023). Over its first minute the new one read +4.64 ppm (sigma 0.027). With the modulation index included, the two were 1.37 sigma apart, inside the limit of 2, so the page linked them.

Two features, a threshold, a decision. It is about the smallest classifier you could write. Which raises the obvious question: how often is it wrong?

## Evaluating Without Labels

Here is the problem. Nobody hands you a list of which addresses really belonged to the same phone. The whole point of address rotation is that this list does not exist. So you cannot compute accuracy the normal way.

The author's answer is the part I like most. A device that changes its address stops the old one before starting the new one. So if two changeable addresses are heard **at the same time**, they are taken to be two different transmitters. Every simultaneous pair is a free negative example: a pair the matcher should not link. Run the matching rule over all of them and count how many it would have linked anyway.

In the recording, 105 such pairs were heard together, and 6 of them fell within 2 sigma. That is about 6%. The write-up is careful about what that number is worth, and the care is the lesson:

- **Small samples get a bound, not a rate.** Six hits in 105 tries puts the chance per pair below 12% at 95% confidence (the exact binomial bound is 12.0%). "About 6%" is the headline; "under 12%" is what the data supports.
- **The labels are noisy.** A phone can advertise under two addresses at once. Some of those "two transmitters" may be one device, which means some of the six may not be errors at all. So the figure is an upper bound on chance matches, not an estimate of them.
- **The samples are not independent.** The 105 pairs are built from 31 addresses, each appearing in several pairs. The confidence bound assumes independence it does not quite have.

The repo ships the recording and the script that does the counting, and rerunning it gives the same 6 of 105. A number you can reproduce, stated with its caveats, is worth more than a cleaner number you have to take on trust.

Notice also what the free negatives do not give you. They measure how often two different devices look alike. They say nothing about how often the same device fails to match itself across a swap. There is no free source of positives.

## Drift Is Distribution Shift

Crystals drift as they warm. A phone heats up in a pocket, on a charger, in a hand. In the recording, long-lived devices moved by a median of about 0.06 ppm over their life, and some by 0.3 to 0.9 ppm. Meanwhile the measurement sigma for each device was about 0.01 ppm.

Put those together and you get a familiar failure. The more packets you average, the more confident the measurement looks, while the thing being measured quietly moves underneath it. Compare an old address's whole-life average against its successor's, and a device can sit many sigma away from *itself*.

The fix is windowing. Compare only the old address's last minute against the new address's first minute, where the drift has had no time to grow. On the same recording, whole-life averages found 3 address changes. The one-minute windows found 8.

Anyone who has watched a model degrade because production data wandered away from the training set will recognise this. Tight error bars on stale data are not precision.

## Base Rates: The Crowd of Lookalikes

A fingerprint is only useful if it is rare. In the recording, about a dozen Apple addresses sat within 0.4 ppm of each other. Same maker, similar parts, crystals cut close together. Inside that crowd the page repeatedly flagged addresses heard at the same time as possibly sharing one crystal. As the method notes put it, that is a crowd the quartz alone does not sort out. (Elsewhere in the recording, among devices that advertise no maker at all, one new address fit two old ones equally well, and the page said so: 2 CRYSTALS MATCH.)

So the matcher's error rate is not a property of the matcher. It depends on the room. A lone device with an unusual crystal stands out clearly. In a room full of similar phones, the same threshold says much less.

## What the Study Found

The research behind this is Givehchian, Bhaskar and colleagues at UC San Diego: ["Evaluating Physical-Layer BLE Location Tracking Attacks on Mobile Devices"](https://wcsng.ucsd.edu/files/sp22_paper.pdf), IEEE Symposium on Security and Privacy 2022 ([IEEE Xplore](https://ieeexplore.ieee.org/document/9833758)). Their features were the carrier frequency offset plus I/Q offset, another transmitter imperfection, rather than modulation index.

Across two 20-hour collections they observed 647 unique devices, and 47.1% of them (305) had a unique fingerprint. Roughly half, in other words: a real risk for some devices, no use against others. They also found that temperature changes can severely limit tracking, which matches the drift above.

Their conclusion about defences is the uncomfortable part. Because the imperfections are baked into the radio hardware, the paper says this cannot be defended against with a simple software or firmware update. The defence they propose is a change to the chipset itself: add a random, time-varying extra frequency offset so the crystal's own error is hidden.

One small lesson in reading sources. The sdrtop method notes summarise the study as finding that cheap receivers blurred the fingerprint. The paper's own test points the other way: a $179 LimeSDR-Mini measured a single iPhone's offset with a standard deviation of 114 Hz, against 102 Hz for a $3,400 USRP. About as stable. (To be fair, the paper's abstract does list inexpensive radios among the challenges, and both of those radios used temperature-compensated oscillators. The author's own receiver runs unreferenced, and the method notes say its drift is not in the sigma.) It does not change the page's conclusions, and it only surfaced because the notes linked the paper. Summaries drift too. Check the source when it is one click away.

## Designing for Dual Use

Something that can link a phone's addresses can be misused, and the page is built by someone who has clearly thought about that. Every match is labelled as a question, and the write-up says so in as many words: "It is a question, not an identification." Addresses are masked at the source, so the page shows a maker and a number rather than an address. It stores nothing. The README asks people to watch only their own devices and says plainly that following a person without consent is unlawful in many places.

Those are defaults, not locks, and the author says that too. But defaults matter. A tool that presents its output as a clue, with the uncertainty attached, teaches its users to treat it as one.

## Try the Trade-off Yourself

The explorer below runs the same kind of matcher on a **simulated** room. I did not use the author's recording, which holds the fingerprints of real neighbours. Every device here is generated from a fixed seed.

Because it is a simulation, it can show something the real page never can: which links are actually right. Drag the threshold and watch both sides of the trade move. At 2 sigma it links 12 of the 14 true address changes, 16 of the 167 pairs heard together match by chance, and one new address gets tied to the wrong phone. Tighten it to 1 sigma and most of the chance matches fall away, along with half of the true links. Loosen it and you catch every change, at the price of many more chance matches. Then switch the matcher to whole-life averages and watch drift undo most of the true links: at the same 2 sigma, it finds 3.

## A Clue to Weigh, Not a Name

Address rotation still does its job against the cheap attack, the listener who only reads addresses. What the quartz shows is that privacy at one layer does not cover the layers beneath it, and that the fix for this one lives in hardware.

The evaluation habits are the part I'll carry around. Find the labels the world gives you for free. Report a bound when the sample is small. Say where the labels are noisy. Window your comparisons when the thing you are measuring drifts. And remember the base rate, because a match in a crowd of lookalikes means little. Done honestly, all of that turns a fingerprint into what it should be: a clue to weigh, not a name.
