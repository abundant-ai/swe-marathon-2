
Struct S1 [ R1 11., R2 22., Str1 "string1", L1 {111., 222., 333.}, SL Str[{"s_a", "s_b", "s_c"}] ];
Struct S2 [ Type 1 ];
Struct S3 [ Type 2, Tag 10 ];
t4 = Struct S4 [ Type 3 ];
Printf("tags %g %g %g %g", S1, S2.Tag, S3, t4);
Struct NS::A [ Type 1 ];
Struct NS::B [ Type 2 ];
Struct NS::C [ Type 3 ];
Printf("%g %g %g", NS::B.Type, NS::A.Tag, NS::C);
Printf("%g %g", S1.L1(1), #S1.L1());
ll() = S1.L1();
Printf("%g %g %g", ll());
Printf(S1.Str1);
Printf(Str[S1.SL(2)]);
Printf("#SL %g", #S1.SL());
sl() = Str[S1.SL()];
Printf(sl(0));
Printf("dim %g %g %g", DimNameSpace(), DimNameSpace(NS), DimNameSpace(Nope));
Printf(NameStruct[#2]);
Printf(NameStruct[NS::#3]);
For i In {1:DimNameSpace(NS)}
  id~{i} = NameStruct[NS::#i];
  Printf(StrCat(id~{i}, Sprintf(" -> %g", NS::S2N[id~{i}].Type)));
EndFor
Struct NS::B (Append) [ Extra 222 ];
Printf("%g", NS::B.Extra);
Struct T::E [ Enum, NONE, PHYS, SKIN ];
Struct T::E2 [ Enum, A 10, B, C 20, D ];
Struct T::E (Append) [ Enum, CUT ];
Printf("%g %g %g %g", T::E.NONE, T::E.SKIN, T::E.CUT, T::E2.D);
Printf("%g %g", T::E2.B, T::E2.C);
Struct S2 [ Type 5 ];
Printf("%g", S1.NoMember);
Printf("%g", NoStruct.X);
Printf("%g", NoNS::S.X);
S1.R1 = 5;
Printf("%g", S1.R1);
