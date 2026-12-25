# Real three-view source candidates (staged, not acceptance data)

Only the two locally stored photographs below have explicit CC0 evidence. These are real single photographs, not synthetic images; neither object currently qualifies for a real deviation test because metric dimensions and independent calibration are absent, and required views are incomplete.

| Class | Candidate and identity | Photo/view | Rights and local status | Missing |
|---|---|---|---|---|
| Meiping | Musée Guimet MA 4172, Longquan celadon, Song/Yuan | [Commons file](https://commons.wikimedia.org/wiki/File:Meiping_vase_with_horizontal_grooves_design_-_Song_or_Yuan_dynasty_-_13e-14e_si%C3%A8cle_-_mus%C3%A9e_Guimet_-_MA_4172.jpg), [direct original](https://upload.wikimedia.org/wikipedia/commons/1/1c/Meiping_vase_with_horizontal_grooves_design_-_Song_or_Yuan_dynasty_-_13e-14e_si%C3%A8cle_-_mus%C3%A9e_Guimet_-_MA_4172.jpg), one upright oblique/front display view | CC0 1.0 shown on file page; stored at `ma4172/photo.jpg` | mm dimensions, top and side, independent calibration |
| Large dish | Chazen Museum of Art, Ming Chinese porcelain; accession not supplied by photo page | [Commons file](https://commons.wikimedia.org/wiki/File:Large_decorated_dish,_China,_Ming_Dynasty,_porcelain_-_Chazen_Museum_of_Art_-_DSC01647.JPG), [direct original](https://upload.wikimedia.org/wikipedia/commons/9/9c/Large_decorated_dish%2C_China%2C_Ming_Dynasty%2C_porcelain_-_Chazen_Museum_of_Art_-_DSC01647.JPG), one oblique interior view | CC0 1.0 shown on file page; stored at `chazen_dish/photo.jpg` | accession, mm dimensions, side/profile, independent calibration |
| Various-glaze large vase | Palace Museum, object 故00154493, 86.4 cm high, mouth 27.4 cm, foot 33 cm | Official [collection page](https://www.dpm.org.cn/collection/ceramic/226759.html) lists main, reverse, mark images, but rights/reuse and precise camera views not established here | Not stored | explicit reusable license and permission, verify each original image/view |
| Father Yi Ding | Palace Museum, object 新00008613, total height 28.7 cm, mouth diameter 24 cm | Official [collection page](https://www.dpm.org.cn/collection/bronze/229529.html); two images listed | Not stored | explicit reusable license, exact view/source image URLs, calibration |
| Guanyin | Candidate only: British Museum Guanyin image, museum no. 1952,1217.1 | [Commons file](https://commons.wikimedia.org/wiki/File:Guanyin,_British_Museum.jpg), one front view | Public Domain Mark on Commons, not CC0; not stored per this pack's policy | no CC0 image; exact dimensions and additional views not verified |

## API and archive leads checked

- The Met API documents `primaryImage` and `additionalImages` for images belonging to one object and says its Open Access images are public domain: [API docs](https://metmuseum.github.io/). Candidate object APIs still need item-specific query and per-image view review.
- Art Institute of Chicago API documents `image_id`/`alt_image_ids` and its IIIF endpoints: [API docs](https://api.artic.edu/docs/). An `alt_image_ids` list is not evidence of distinct physical views; each image must be opened and identified.
- Smithsonian National Museum of Asian Art record for meiping S2012.9.3418 exposes an IIIF manifest, 24.5 × 14.5 cm dimensions, and `Usage Conditions Apply`: [record](https://asia.si.edu/explore-art-culture/collections/search/edanmdm%3Afsg_S2012.9.3418/). Not stored.
- A Commons excavation photograph of ceramics at An Son says a meter stick is in frame: [file page](https://commons.wikimedia.org/wiki/File:Photo_of_ceramics_in_excavation_unit_at_An_Son.jpg). It depicts broken/contextual fragments, not one complete target artifact, so it is not suitable for this object's dimensional test.

## Acceptance status

No candidate has a complete, same-object top/front/side photographic set with independently sourced metric measurements and calibration. Do not run or report real dimensional deviation acceptance from these two local photographs. This pack only provides data-integrity and image-decode checks; synthetic pipeline tests remain separate.
