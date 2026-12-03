# PhantomScan 3D view (standalone)

A self-contained 3D page for the demo: voxel-cloud lungs, the seal shown as a stack of signed slices, physics sweep, tamper-region heat cloud, and an "Inside the region" view (pulled-apart slices, noise residual, anomaly voxels, axial/coronal/sagittal planes).

- Served by Next.js at `/3d/index.html` (it is a static file in `public/`).
- Uses three.js r128 from cdnjs; no npm dependencies.
- **Sample data:** the four scans (CT-0217, CT-0388, CT-0054, CT-0611) and their scores are illustrative and generated in the page. It does not call the backend yet.
- **Hand control** needs a webcam and an https (or localhost) origin; it loads MediaPipe hand landmarks from jsDelivr and the model from Google storage.

Research demo. Not for clinical use.
