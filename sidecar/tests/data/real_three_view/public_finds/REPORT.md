# Pack-37 calibrated public-find checks

## Result

The two licensed source images tested here pass the specified numeric tolerance on the views whose axes can be matched to independent published dimensions. The original JPEGs are stored unchanged; the view crops below were created in memory at source resolution, without resizing, and are not checked in. This exercises `inspect_image` and `process_photo_contour` on each isolated panel, not the entire desktop UI or the photo upload/crop flow. No product code or configuration was changed.

`inspect_image` suggests an Otsu threshold and border-derived foreground polarity (`sidecar/packstudio_sidecar/contour.py:142-152`); `process_photo_contour` accepts those values and returns candidate count plus fitted millimetre bounds (`:961-1025`, `:1065-1071`). Auto polarity chooses dark for all tested isolated crops. The public manual-calibration instructions ask for ruler endpoint clicks and a real interval (`docs/acceptance-v1.md:79-82`), and the side editor uses `auto` (`src/components/SideViewEditor.vue:358-364`) and passes the full current image plus threshold/mode (`:454-462`). No documented automatic ruler exclusion was found; the crops in this check are explicitly operator-prepared test inputs.

## 594432 Mercury figurine

Source: [Commons file](https://commons.wikimedia.org/wiki/File:Figurine_(FindID_594432).jpg), [PAS FindID 594432](https://finds.org.uk/database/artefacts/record/id/594432). Attribution: Suffolk County Council, Gemma Stewart; credit line The Portable Antiquities Scheme / Trustees of the British Museum. License: [CC BY-SA 2.0](https://creativecommons.org/licenses/by-sa/2.0/). The source JPEG in this directory is unchanged. Tests write temporary lossless PNG crops without resizing or truncating the object. Each crop adapts the CC BY-SA 2.0 source; a distributed crop must say it was cropped and retain the same attribution and CC BY-SA 2.0 license.

The independently published dimensions used here are 63.29 mm overall height, 28.49 mm maximum width, and 11.87 mm profile thickness. The ruler interval was read from the source ruler at endpoints (352, 3290) and (705, 3290): 353 px / 10 mm = **35.3 px/mm**. This calibration comes only from the ruler, not from object dimensions.

| Isolated source panel | Crop xyxy (source px) | Otsu / auto | Candidates | Selected bbox (crop px) | Measured vs reference | Signed error | Tolerance | Result |
| --- | ---: | --- | ---: | ---: | --- | --- | ---: | --- |
| Wide face, front/three-quarter apparent view | (2700,500)-(3888,3300) | 168 / dark | 2 | (26.5,241.5)-(1034.6,2534.5) | width 28.5576 vs 28.49 mm | +0.0676 mm, +0.24% | 2.0000 mm | pass |
| same | | | | | height 64.9575 vs 63.29 mm | +1.6675 mm, +2.63% | 3.1645 mm | pass |
| Profile | (0,500)-(650,3300) | 176 / dark | 2 | (71.1,275.4)-(519.6,2546.2) | thickness 12.7040 vs 11.87 mm | +0.8340 mm, +7.03% | 2.0000 mm | pass |
| same | | | | | height 64.3292 vs 63.29 mm | +1.0392 mm, +1.64% | 3.1645 mm | pass |

The profile thickness error is +7.03%, but it passes only because the configured tolerance floor is 2 mm (the measured error is +0.8340 mm). Both selected bounds stay inside their crop boundaries. For the selected wide-face contour, 187 fitted boundary points lie in the upper head/cap band y=200..650 crop px; their x span is 198.6..843.9 px (645.4 px, about 18.3 mm). This shows the visible winged cap/head envelope is represented by the fitted contour. It does not establish recovery of missing arms or other absent material. The collage also has a partial cap/top presentation and at least two other oblique/front/rear panels; those have no confirmed orthographic axis-to-dimension mapping here and are left unmeasured.

## 796466 cast lead-alloy weight

Source: [Commons file and metadata](https://commons.wikimedia.org/wiki/File:A_complete_cast,_Post_Medieval_lead-alloy_weight._AD_1600-1800._(FindID_796466).jpg), [PAS FindID 796466](https://finds.org.uk/database/artefacts/record/id/796466). Attribution: The Portable Antiquities Scheme, photographer Edwin Wood. License: [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/). The source JPEG in this directory is unchanged. Tests write temporary lossless PNG crops without resizing or truncating the object. This source does not carry ShareAlike; any redistributed crop must identify the crop and retain attribution and CC BY 2.0.

The source record states 18.9 mm height, 15.7 mm base diameter, and 14 mm top diameter. On the horizontal centimetre ruler, the measured 10 mm interval is between (267,2390) and (793,2390) (526 px / 10 mm = **52.6 px/mm**). The test checks the top view against the published 14 mm top diameter on both axes, and the side view against the base diameter and height.

| View | Crop xyxy (source px) | Otsu / auto | Candidates | Selected bbox (crop px) | Measured vs reference | Signed error | Tolerance | Result |
| --- | ---: | --- | ---: | ---: | --- | --- | ---: | --- |
| Top | (300,100)-(1300,1050) | 207 / dark | 1 | (157.9,91.1)-(816.7,859.2) | x 12.5243 vs 14.00 mm | -1.4757 mm, -10.54% | 2.0000 mm | pass |
| same | | | | | y 14.6032 vs 14.00 mm | +0.6032 mm, +4.31% | 2.0000 mm | pass |
| Side | (300,1050)-(1300,2110) | 208 / dark | 1 | (93.7,45.5)-(899.5,1011.5) | base diameter 15.3194 vs 15.70 mm | -0.3806 mm, -2.42% | 2.0000 mm | pass |
| same | | | | | height 18.3650 vs 18.90 mm | -0.5350 mm, -2.83% | 2.0000 mm | pass |

The top-view x error is -10.54% and passes only because the tolerance floor is 2 mm; the measured top-view axes differ by 2.0789 mm (14.6032 - 12.5243). The source confirms both axes correspond to the top diameter, but the cause of their disagreement is not established by this evidence. No explanation is inferred. Both selected bounds are inside their respective crops. The source collage has only one top and one side view; no third orthographic view is claimed or fabricated.

## Other requested IDs

- **116195 spindle whorl:** recorded as the previously observed extraction failure only. No image is included because Commons licensing information conflicted between structured statements (CC BY-SA 2.0 and 4.0) and was not resolved for redistribution. Prior evidence: with the ruler in frame, auto selected the ruler; ruler-excluded runs yielded a partial selected contour or a crop-frame selection at crop-specific Otsu. No measurement or deviation is accepted and this known failure did not trigger another product change.
- **957429 flat circular disk brooch:** unmeasurable. No reliable original collage/file URL, view assignment, calibrated ruler endpoints, independent dimensions, author attribution, or license version could be established; no substitute image was used.

## Reproduction

From `sidecar/`, with the project Python dependencies installed:

```sh
python -m unittest tests/test_pack37_public_find_calibration.py -v
```

The test hashes and decodes each unchanged JPEG, recomputes ruler scale from recorded pixel endpoints, calls the regular `inspect_image` and `process_photo_contour` implementations against temporary lossless full-resolution PNG crops, and checks candidate counts, millimetre bounds, crop-pixel bounds, and the stated tolerances. It also checks that 116195 has no bundled image and 957429 remains blocked on source evidence.
