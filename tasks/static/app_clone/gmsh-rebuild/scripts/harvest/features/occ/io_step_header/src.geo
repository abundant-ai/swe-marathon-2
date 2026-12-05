SetFactory("OpenCASCADE");
General.Terminal = 1;

Box(1) = {0,0,0,1,1,1};
Sphere(2) = {2,0,0,0.5};
Cylinder(3) = {4,0,0,0,0,1,0.3};
Color Red{ Volume{1}; }
Color Blue{ Surface{7}; }
Color {10,200,30}{ Volume{3}; }

Geometry.OCCSTEPDescription = "my description";
Geometry.OCCSTEPImplementationLevel = "2;1";
Geometry.OCCSTEPModelName = "harvest model";
Geometry.OCCSTEPTimeStamp = "2020-01-01T00:00:00";
Geometry.OCCSTEPAuthor = "someone";
Geometry.OCCSTEPOrganization = "org";
Geometry.OCCSTEPPreprocessorVersion = "pp 1";
Geometry.OCCSTEPOriginatingSystem = "harvest";
Geometry.OCCSTEPAuthorization = "none";
Geometry.OCCSTEPSchemaIdentifier = "AUTOMOTIVE_DESIGN";
Geometry.OCCTargetUnit = "M";
